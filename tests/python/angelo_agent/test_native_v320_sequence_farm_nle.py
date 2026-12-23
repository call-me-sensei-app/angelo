# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side unit & integration tests for v3.2.0 Frame Store, CAS Delta Farm & Zero-Blender NLE."""

from __future__ import annotations

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest
import wave
import zlib

_REPO_ROOT = Path(__file__).resolve().parents[3]
for _rel in ("scripts/addons_core", "scripts/angelo"):
    _p = str(_REPO_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np

from angelo_agent import (
    cas_chunk_sync,
    frame_store,
    providers_page_compute,
    server_farm_scheduler,
    server_offload_client,
    video_conform,
    video_conform_ffmpeg,
)
import angelo_server


def _write_png(path, rgb_u8):
    h, w, _ = rgb_u8.shape
    raw = b"".join(b"\x00" + rgb_u8[y].tobytes() for y in range(h))

    def _chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 1)) + _chunk(b"IEND", b""))
    return Path(path)


def _write_wav(path, freq=440.0, duration_s=1.0, sample_rate=48000, amp=0.25):
    n = int(round(duration_s * sample_rate))
    samples = bytearray()
    for i in range(n):
        val = int(round(amp * 32767.0 * math.sin(2.0 * math.pi * freq * i / sample_rate)))
        samples.extend(struct.pack("<hh", val, val))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(samples))
    return Path(path)


def _make_synthetic_blend_v1(blocks):
    """Build a valid Blender 5.3 LargeBHead8 binary stream for exact DNA block chunking tests."""
    bhead = struct.Struct("<4siQqq")
    parts = [b"BLENDER17-01v0503"]
    for idx, (code, payload) in enumerate(blocks):
        parts.append(bhead.pack(code, 1, 0x10000 + idx * 16, len(payload), 1))
        parts.append(payload)
    parts.append(bhead.pack(b"ENDB", 0, 0, 0, 0))
    return b"".join(parts)


class _DummyPool:
    def __init__(self, ws_root):
        self.workspace_root = Path(ws_root).resolve()
        self.allowed_input_roots = ()
        self.num_workers = 1
        self.job_timeout = 30.0

    def health(self):
        return {"status": "ready", "workers_alive": 1, "workers_idle": 1, "workers_target": 1}


class FrameStoreSparseRepairTests(unittest.TestCase):
    def test_7_to_0_to_3_sparse_repair_and_integrity_eviction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = frame_store.FrameStore(root / "fs", max_bytes=4 * 1024 * 1024)
            cohort = frame_store.hardware_cohort_id(engine="CYCLES", device="GPU", backend="METAL")
            frames = list(range(1, 8))  # 7 frames

            def _key(f):
                return frame_store.compute_frame_key(
                    scene_digest="a" * 64,
                    frame=f,
                    render_settings={"w": 32, "h": 32, "samples": 16},
                    pass_name="BEAUTY",
                    cohort=cohort,
                )

            plan0 = store.plan_sparse_frames(frames, _key)
            self.assertEqual(plan0["dirty_count"], 7)
            self.assertEqual(plan0["cached_count"], 0)

            # Populate all 7 frames.
            for f in frames:
                img = np.full((32, 32, 3), f * 25, dtype=np.uint8)
                src = _write_png(root / f"src_{f:04d}.png", img)
                store.put(_key(f), src, metadata={"frame": f})

            # Warm check: 0 frames dirty!
            plan1 = store.plan_sparse_frames(frames, _key)
            self.assertEqual(plan1["dirty_count"], 0)
            self.assertEqual(plan1["cached_count"], 7)
            self.assertEqual(plan1["hit_rate"], 1.0)

            # Corrupt 2 cached PNGs in the store + remove 1 -> exact 3 frames to repair!
            for corrupt_f in (2, 5):
                k = _key(corrupt_f)
                blob = store.root / "objects" / k[:2] / f"{k}.png"
                blob.write_bytes(blob.read_bytes()[:20])  # truncated PNG
            k7 = _key(7)
            (store.root / "objects" / k7[:2] / f"{k7}.png").unlink()

            plan2 = store.plan_sparse_frames(frames, _key)
            self.assertEqual(plan2["dirty_frames"], [2, 5, 7])
            self.assertEqual(plan2["cached_frames"], [1, 3, 4, 6])
            self.assertGreaterEqual(store.stats()["repairs"], 2)

            # Cohort isolation: different hardware cohort produces distinct keys.
            other_cohort = frame_store.hardware_cohort_id(engine="CYCLES", device="GPU", backend="OPTIX")
            self.assertNotEqual(cohort, other_cohort)
            self.assertNotEqual(
                _key(1),
                frame_store.compute_frame_key(
                    scene_digest="a" * 64, frame=1, render_settings={"w": 32, "h": 32, "samples": 16},
                    pass_name="BEAUTY", cohort=other_cohort,
                ),
            )

            # Materialize intact frame & verify integrity.
            out_p = root / "mat" / "f0001.png"
            self.assertTrue(store.materialize(_key(1), out_p))
            self.assertTrue(frame_store.verify_frame_integrity(out_p)[0])

    def test_rejects_corrupt_or_symlink_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = frame_store.FrameStore(root / "fs")
            bad = root / "bad.png"
            bad.write_bytes(b"not a png at all")
            k = frame_store.compute_frame_key(scene_digest="b" * 64, frame=1)
            with self.assertRaises(ValueError):
                store.put(k, bad)
            good = _write_png(root / "good.png", np.full((16, 16, 3), 120, dtype=np.uint8))
            link = root / "link.png"
            os.symlink(good, link)
            self.assertFalse(frame_store.verify_frame_integrity(link)[0])


class CasChunkDeltaAndServerTests(unittest.TestCase):
    def test_blend_block_dedup_over_90_percent_and_http_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "server_ws"
            ws.mkdir()
            pool = _DummyPool(ws)
            token = "test_secret_token_v320_cas_123456"
            srv = angelo_server.AngeloHTTPServer(("127.0.0.1", 0), pool, auth_token=token, mode="stateless")
            port = srv.server_address[1]
            url = f"http://127.0.0.1:{port}"
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                # 16 large ~100 KiB mesh datablocks (~1.6 MB) + 1 small object block.
                rng = np.random.default_rng(7)
                blocks_v1 = [(b"ME\x00\x00", rng.bytes(100 * 1024)) for _ in range(16)]
                blocks_v1.append((b"OB\x00\x00", b"CubeTransformV1" + b"\x00" * 512))
                f_v1 = root / "scene_v1.blend"
                f_v1.write_bytes(_make_synthetic_blend_v1(blocks_v1))

                # Cold CAS upload.
                res1 = server_offload_client.upload_scene_cas_delta(url, token, f_v1, allow_insecure_http=True)
                self.assertIsNotNone(res1)
                self.assertTrue(res1["upload_id"].endswith(".blend"))
                self.assertEqual(res1["chunks_uploaded"], res1["chunks_total"])
                assembled1 = ws / "_uploads" / res1["upload_id"]
                self.assertEqual(assembled1.read_bytes(), f_v1.read_bytes())

                # Edit ONLY the small object block -> >= 90% chunk reuse!
                blocks_v2 = list(blocks_v1[:-1]) + [(b"OB\x00\x00", b"CubeTransformV2" + b"\x01" * 512)]
                f_v2 = root / "scene_v2.blend"
                f_v2.write_bytes(_make_synthetic_blend_v1(blocks_v2))
                res2 = server_offload_client.upload_scene_cas_delta(url, token, f_v2, allow_insecure_http=True)
                self.assertGreaterEqual(res2["dedup_ratio"], 0.90)
                self.assertLess(res2["uploaded_bytes"], f_v2.stat().st_size * 0.10)
                assembled2 = ws / "_uploads" / res2["upload_id"]
                self.assertEqual(assembled2.read_bytes(), f_v2.read_bytes())

                # Frame store HTTP stats endpoint.
                fs_resp = server_offload_client.frame_store_stats(url, token, allow_insecure_http=True)
                self.assertTrue(fs_resp["ok"])
                self.assertIn("entries", fs_resp["frame_store"])
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=5.0)


class FarmRenderSchedulerTests(unittest.TestCase):
    def test_mixed_cohort_calibration_quarantine_fault_recovery_and_cache_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = frame_store.FrameStore(root / "fs")
            fail_once = {"done": False}

            def _make_worker(wid, cohort, *, noise=0, color_shift=0, flaky=False):
                def _render(frames, out_dir):
                    if flaky and not fail_once["done"]:
                        fail_once["done"] = True
                        raise RuntimeError("Transient GPU worker crash")
                    out = {}
                    for f in frames:
                        base = np.full((32, 32, 3), (40 + f * 10) % 240, dtype=np.uint8)
                        if noise:
                            base = np.clip(base.astype(np.int16) + noise, 0, 255).astype(np.uint8)
                        if color_shift:
                            base[..., 0] = np.clip(base[..., 0].astype(np.int16) + color_shift, 0, 255).astype(np.uint8)
                        out[f] = _write_png(Path(out_dir) / f"f_{f:04d}.png", base)
                    return out

                return server_farm_scheduler.FarmWorkerNode(worker_id=wid, cohort=cohort, render_batch_fn=_render)

            w_metal = _make_worker("mac_metal", "darwin-metal", flaky=True)
            w_optix = _make_worker("linux_optix", "linux-optix", noise=1)  # MAE ~0.004 <= 0.02 -> accepted!
            w_bad = _make_worker("bad_driver", "broken-gpu", color_shift=150)  # MAE ~0.20 > 0.02 -> rejected!

            sched = server_farm_scheduler.FarmRenderScheduler(
                [w_metal, w_optix, w_bad],
                store=store,
                lease_batch_size=2,
                max_cohort_mae=0.02,
            )
            res = sched.render_sequence(
                frames=list(range(1, 9)),
                output_dir=root / "seq_out",
                scene_digest="c" * 64,
                render_settings={"w": 32, "h": 32},
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["frames_total"], 8)
            self.assertEqual(res["frames_cached"], 0)
            self.assertEqual(res["frames_rendered"], 8)
            self.assertEqual(res["frames_failed"], [])
            # Verify cohort calibration accepted metal & optix, rejected bad_driver!
            cohorts = res["calibration"]["cohorts"]
            self.assertTrue(cohorts["darwin-metal"]["accepted"])
            self.assertTrue(cohorts["linux-optix"]["accepted"])
            self.assertFalse(cohorts["broken-gpu"]["accepted"])
            self.assertNotIn("bad_driver", res["worker_stats"])

            # Second pass hits FrameStore 100%: 0 frames rendered!
            res2 = sched.render_sequence(
                frames=list(range(1, 9)),
                output_dir=root / "seq_out_2",
                scene_digest="c" * 64,
                render_settings={"w": 32, "h": 32},
            )
            self.assertTrue(res2["ok"])
            self.assertEqual(res2["frames_cached"], 8)
            self.assertEqual(res2["frames_rendered"], 0)
            self.assertEqual(res2["hit_rate"], 1.0)


class IncrementalConformNleTests(unittest.TestCase):
    def test_zero_blender_conform_zero_reencode_audio_remix_and_shot_swap(self):
        ff_bin = video_conform_ffmpeg.find_ffmpeg_binary("ffmpeg")
        if not ff_bin:
            self.skipTest("ffmpeg binary not available on host")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Generate 2 PNG shots (12 frames @ 24 fps = 0.5s each) + 2 WAV tracks.
            shot1_frames = [
                _write_png(root / "s1" / f"f_{i:04d}.png", np.full((180, 320, 3), (30 + i * 12, 80, 180), dtype=np.uint8))
                for i in range(12)
            ]
            shot2_frames = [
                _write_png(root / "s2" / f"f_{i:04d}.png", np.full((180, 320, 3), (180, 60 + i * 10, 40), dtype=np.uint8))
                for i in range(12)
            ]
            shot2_alt = [
                _write_png(root / "s2b" / f"f_{i:04d}.png", np.full((180, 320, 3), (40, 200, 60 + i * 10), dtype=np.uint8))
                for i in range(12)
            ]
            wav1 = _write_wav(root / "vo.wav", freq=440.0, duration_s=1.0)
            wav2 = _write_wav(root / "bgm.wav", freq=220.0, duration_s=1.0)

            eng = video_conform.IncrementalConformEngine(root / "nle_proj")
            tl_v1 = {
                "width": 320,
                "height": 180,
                "fps": 24,
                "codec": "h264",
                "video_shots": [
                    {"id": "s1", "frames": [str(p) for p in shot1_frames]},
                    {"id": "s2", "frames": [str(p) for p in shot2_frames]},
                ],
                "audio_tracks": [
                    {"id": "vo", "source": str(wav1), "start_s": 0.0, "gain_db": 0.0},
                    {"id": "bgm", "source": str(wav2), "start_s": 0.0, "gain_db": -6.0},
                ],
                "mastering": {"target_lufs": -14.0, "true_peak_db": -1.0, "lra": 11.0},
            }

            # 1. Cold conform: 2 video encodes, 1 audio encode.
            r1 = eng.conform(tl_v1, root / "master_v1.mp4", message="initial cut", bookmark="v1")
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["video_encodes"], 2)
            self.assertEqual(r1["audio_encodes"], 1)
            self.assertTrue(Path(r1["output_path"]).is_file())
            if r1["probe"]:
                self.assertEqual(r1["probe"]["width"], 320)
                self.assertEqual(r1["probe"]["height"], 180)
                self.assertEqual(r1["probe"]["video_codec"], "h264")
                self.assertEqual(r1["probe"]["audio_codec"], "aac")

            # 2. Warm audio remix: 0 video encodes!
            tl_remix = json_clone(tl_v1)
            tl_remix["audio_tracks"][1]["gain_db"] = -12.0
            r2 = eng.conform(tl_remix, root / "master_remix.mp4", message="quieter music", bookmark="remix")
            self.assertEqual(r2["video_encodes"], 0)
            self.assertEqual(r2["video_shots_cached"], 2)
            self.assertEqual(r2["audio_encodes"], 1)

            # 3. Warm shot swap (shot 2 only, audio unchanged): 1 video encode, 0 audio encodes!
            tl_swap = json_clone(tl_remix)
            tl_swap["video_shots"][1] = {"id": "s2_alt", "frames": [str(p) for p in shot2_alt]}
            r3 = eng.conform(tl_swap, root / "master_swap.mp4", message="swapped shot 2")
            self.assertEqual(r3["video_encodes"], 1)
            self.assertEqual(r3["video_shots_cached"], 1)
            self.assertEqual(r3["audio_encodes"], 0)
            self.assertTrue(r3["audio_cached"])

            # 4. Warm no-op rebuild: 0 video encodes, 0 audio encodes!
            r4 = eng.conform(tl_swap, root / "master_noop.mp4", commit=False)
            self.assertEqual(r4["video_encodes"], 0)
            self.assertEqual(r4["audio_encodes"], 0)

            # 5. History, bookmarks & undo/redo!
            hist = eng.history_info()
            self.assertEqual(hist["commits"], 3)
            self.assertIn("v1", hist["bookmarks"])
            self.assertLess(hist["history_bytes"], 16 * 1024)
            u = eng.undo()
            self.assertEqual(u["commit_id"], r2["commit"]["commit_id"])
            rd = eng.redo()
            self.assertEqual(rd["commit_id"], r3["commit"]["commit_id"])
            self.assertEqual(eng.get_timeline("v1")["audio_tracks"][1]["gain_db"], -6.0)

            # 6. HTTP /v1/conform endpoint + confinement test on loopback server.
            ws = root / "srv_ws"
            ws.mkdir()
            # Copy inputs inside server workspace for confined access.
            in_dir = ws / "media"
            in_frames = [
                _write_png(in_dir / f"f_{i:04d}.png", np.full((128, 128, 3), 90 + i * 5, dtype=np.uint8))
                for i in range(6)
            ]
            pool = _DummyPool(ws)
            token = "test_secret_token_v320_nle_123456"
            srv = angelo_server.AngeloHTTPServer(("127.0.0.1", 0), pool, auth_token=token, mode="stateless")
            url = f"http://127.0.0.1:{srv.server_address[1]}"
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                ok_res = server_offload_client.conform_timeline_remote(
                    url, token,
                    {"width": 128, "height": 128, "fps": 24, "video_shots": [{"id": "s", "frames": [str(p) for p in in_frames]}]},
                    project="demo", output_name="demo.mp4", allow_insecure_http=True,
                )
                self.assertTrue(ok_res["ok"])
                self.assertTrue(Path(ok_res["output_path"]).is_file())
                self.assertEqual(ok_res["download_url"], "/v1/conform/demo/files/demo.mp4")

                # Download the conformed MP4 via GET /v1/conform/<project>/files/<name>.
                import urllib.request
                dl_req = urllib.request.Request(
                    f"{url}{ok_res['download_url']}",
                    headers={"Authorization": f"Bearer {token}"},
                )
                with urllib.request.urlopen(dl_req, timeout=15.0) as resp:
                    self.assertEqual(resp.status, 200)
                    dl_bytes = resp.read()
                self.assertEqual(dl_bytes, Path(ok_res["output_path"]).read_bytes())

                # Path outside workspace must be refused with HTTP 403!
                with self.assertRaises(server_offload_client.OffloadError) as ctx:
                    server_offload_client.conform_timeline_remote(
                        url, token,
                        {"width": 128, "height": 128, "fps": 24, "video_shots": [{"id": "esc", "frames": [str(shot1_frames[0])]}]},
                        project="demo", output_name="esc.mp4", allow_insecure_http=True,
                    )
                self.assertEqual(ctx.exception.status_code, 403)

                # Symlink inside workspace pointing outside must also be refused with HTTP 403!
                evil_link = in_dir / "evil_link.png"
                os.symlink(shot1_frames[0], evil_link)
                with self.assertRaises(server_offload_client.OffloadError) as ctx_sym:
                    server_offload_client.conform_timeline_remote(
                        url, token,
                        {"width": 128, "height": 128, "fps": 24, "video_shots": [{"id": "sym", "frames": [str(evil_link)]}]},
                        project="demo", output_name="sym.mp4", allow_insecure_http=True,
                    )
                self.assertEqual(ctx_sym.exception.status_code, 403)

                # Non-media extension (.json) inside workspace must be refused with HTTP 403!
                secret_json = in_dir / "secret.json"
                secret_json.write_text('{"secret":true}', encoding="utf-8")
                with self.assertRaises(server_offload_client.OffloadError) as ctx_ext:
                    server_offload_client.conform_timeline_remote(
                        url, token,
                        {"width": 128, "height": 128, "fps": 24, "video_shots": [{"id": "ext", "frames": [str(secret_json)]}]},
                        project="demo", output_name="ext.mp4", allow_insecure_http=True,
                    )
                self.assertEqual(ctx_ext.exception.status_code, 403)
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=5.0)


class AuditHardeningRegressionTests(unittest.TestCase):
    def test_cas_assemble_amplification_dos_returns_413_and_payload_too_large(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = cas_chunk_sync.CasChunkStore(root / "cas")
            block = b"A" * (64 * 1024)
            digest = hashlib.sha256(block).hexdigest()
            dest, sz = store.put_chunk(digest, block, compressed=False)
            self.assertTrue(dest.is_file())
            self.assertEqual(sz, len(block))
            # Repeat one 64 KiB chunk 20 times -> 1.28 MiB exceeds 512 KiB max_bytes cap!
            manifest = {
                "schema": cas_chunk_sync.SCHEMA_VERSION,
                "file_sha256": hashlib.sha256(block * 20).hexdigest(),
                "total_bytes": len(block) * 20,
                "chunks": [{"sha256": digest, "size": len(block)} for _ in range(20)],
            }
            with self.assertRaises(cas_chunk_sync.PayloadTooLargeError):
                store.assemble_file(manifest, root / "out.blend", max_bytes=512 * 1024)
            self.assertFalse((root / "out.blend").exists())

            # Corrupt zlib raises ValueError cleanly.
            with self.assertRaises(ValueError):
                cas_chunk_sync.decompress_chunk(b"not-valid-zlib")

    def test_frame_store_tampered_meta_ext_never_unlinks_arbitrary_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            victim = root / "victim.txt"
            victim.write_text("keep-me", encoding="utf-8")
            store = frame_store.FrameStore(root / "fs")
            good = _write_png(root / "ok.png", np.full((16, 16, 3), 200, dtype=np.uint8))
            k = frame_store.compute_frame_key(scene_digest="d" * 64, frame=1)
            store.put(k, good, metadata={"depth_bounds_m": [1.5, 25.0]})
            self.assertEqual(store.lookup_meta(k).get("depth_bounds_m"), [1.5, 25.0])
            meta_p = store.root / "objects" / k[:2] / f"{k}.meta.json"
            import json
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
            meta["ext"] = "/../../../victim.txt"
            meta_p.write_text(json.dumps(meta), encoding="utf-8")
            self.assertIsNone(store.lookup(k))
            self.assertTrue(victim.is_file(), "Tampered meta ext must NEVER unlink outside shard!")

    def test_conform_ffmpeg_ssrf_and_injection_and_validation_guards(self):
        with self.assertRaises(ValueError):
            video_conform_ffmpeg._concat_escape("/tmp/a\nfile '/etc/passwd'")
        with self.assertRaises(ValueError):
            video_conform_ffmpeg._validate_video_params(127, 128, 24)  # odd width
        with self.assertRaises(ValueError):
            video_conform_ffmpeg._validate_video_params(128, 128, float("nan"))
        with self.assertRaises(ValueError):
            video_conform_ffmpeg._validate_video_params(128, 128, 24, codec="prores", dest_path="/tmp/x.mp4")
        with self.assertRaises(ValueError):
            video_conform_ffmpeg._validate_trim(2.0, 1.5)
        self.assertEqual(video_conform_ffmpeg.normalize_codec("h265"), "hevc")
        # Confirm history ref traversal is blocked.
        with tempfile.TemporaryDirectory() as tmp:
            eng = video_conform.IncrementalConformEngine(Path(tmp) / "proj")
            with self.assertRaises(KeyError):
                eng.get_timeline("../../etc/passwd")
            with self.assertRaises(ValueError):
                eng.bookmark("bad", commit_id="../../etc/passwd")

    def test_blockout_schema_openapi_mcp_and_discoverability(self):
        from angelo_agent import action_catalog, blockout_video_spec, plan_schema
        import angelo_server_mcp, server_async_api

        # blockout_video_render schema accepts use_frame_store and defaults True.
        validated = action_catalog.validate_operation({
            "kind": "blockout_video_render",
            "target": "scn:" + "0" * 32 + ":0",
            "parameters": {"use_frame_store": False},
        })
        self.assertIs(validated["parameters"]["use_frame_store"], False)
        self.assertTrue(blockout_video_spec.plan_blockout_manifest({})["use_frame_store"])

        # On-demand lookup returns VIDEO_PIPELINE guidance with 0 B upfront impact.
        ans = plan_schema.lookup("ACTIONS", ["blockout_video_render"])
        self.assertIn("VIDEO_PIPELINE", ans.get("guidance", {}))
        self.assertIn("ANGELO_FFMPEG_HW", ans["guidance"]["VIDEO_PIPELINE"])

        # OpenAPI schema and MCP bridge expose all v3.2.0 routes & tools.
        oa = server_async_api.build_openapi_schema(angelo_server.ROUTES)
        self.assertEqual(oa["info"]["version"], "3.2.0")
        for route in (
            "/v1/uploads", "/v1/cas/missing", "/v1/cas/chunks/{sha256}", "/v1/cas/assemble",
            "/v1/frame-store/stats", "/v1/frame-store/clear", "/v1/conform", "/v1/conform/{project}/files/{name}",
        ):
            self.assertIn(route, oa["paths"], route)
        mcp_names = {t["name"] for t in angelo_server_mcp.TOOLS}
        self.assertTrue({"angelo_server_conform", "angelo_server_frame_store"} <= mcp_names)
        submit_tool = next(t for t in angelo_server_mcp.TOOLS if t["name"] == "angelo_server_submit_job")
        self.assertIn("bake_maps", submit_tool["inputSchema"]["properties"]["op"]["enum"])
        self.assertIn("fluid_sim", submit_tool["inputSchema"]["properties"]["op"]["enum"])

    def test_offload_submit_does_not_swallow_401_from_cas_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            ws.mkdir()
            scene = Path(tmp) / "tiny.blend"
            scene.write_bytes(_make_synthetic_blend_v1([(b"OB\x00\x00", b"hello" * 64)]))
            srv = angelo_server.AngeloHTTPServer(
                ("127.0.0.1", 0), _DummyPool(ws), auth_token="correct_token_v320_123456", mode="stateless",
            )
            url = f"http://127.0.0.1:{srv.server_address[1]}"
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                with self.assertRaises(server_offload_client.OffloadError) as ctx:
                    server_offload_client.submit_job(
                        url, "wrong_token_00000000", "bake_maps", {}, scene_file=scene, allow_insecure_http=True,
                    )
                self.assertEqual(ctx.exception.status_code, 401)
                # Empty chunk PUT returns 400 BAD_REQUEST (not 413).
                import urllib.error, urllib.request
                req = urllib.request.Request(
                    f"{url}/v1/cas/chunks/{'0' * 64}",
                    data=b"",
                    headers={"Authorization": "Bearer correct_token_v320_123456", "Content-Length": "0"},
                    method="PUT",
                )
                with self.assertRaises(urllib.error.HTTPError) as http_ctx:
                    urllib.request.urlopen(req, timeout=10.0)
                self.assertEqual(http_ctx.exception.code, 400)
                # POST /v1/frame-store/clear clears cleanly and returns 200.
                clr = server_offload_client.clear_frame_store(
                    url, "correct_token_v320_123456", allow_insecure_http=True,
                )
                self.assertTrue(clr["ok"])
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=5.0)


def json_clone(obj):
    import json
    return json.loads(json.dumps(obj))


if __name__ == "__main__":
    unittest.main(verbosity=2)
