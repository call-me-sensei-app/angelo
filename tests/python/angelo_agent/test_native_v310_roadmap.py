# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive host-side test suite verifying all Angelo v3.1.0 roadmap deliverables & optimizations."""

import suite_isolation  # noqa: F401

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDONS_CORE = ROOT / "scripts/addons_core"
if str(ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(ADDONS_CORE))

from angelo_agent import (  # noqa: E402
    agent_auto_qa,
    agent_macro_library,
    agent_macro_recorder,
    app_version,
    bake_maps_dirty,
    headless_main,
    pbr_udim_stream,
    self_checks,
    server_offload_prefs,
    snapshot_store,
    unreal_render_io,
    v30_pipeline_spec,
    voice,
)


def _cube_mesh(center=(0.0, 0.0, 0.5), half=0.5, invert=False):
    cx, cy, cz = center
    verts = np.array([
        [cx - half, cy - half, cz - half],
        [cx + half, cy - half, cz - half],
        [cx + half, cy + half, cz - half],
        [cx - half, cy + half, cz - half],
        [cx - half, cy - half, cz + half],
        [cx + half, cy - half, cz + half],
        [cx + half, cy + half, cz + half],
        [cx - half, cy + half, cz + half],
    ], dtype=np.float32)
    tris = np.array([
        [0, 2, 1], [0, 3, 2],
        [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4],
        [2, 3, 7], [2, 7, 6],
        [1, 2, 6], [1, 6, 5],
        [3, 0, 4], [3, 4, 7],
    ], dtype=np.int32)
    if invert:
        tris = tris[:, [0, 2, 1]]
    return verts, tris


class V310RoadmapVerificationTests(unittest.TestCase):
    def test_version_identity_is_3_1_0(self):
        self.assertGreaterEqual(app_version.parse(app_version.FALLBACK_VERSION), (3, 1, 0))

    def test_pillar1_gpu_hip_oneapi_sources_and_bridges(self):
        gpu_dir = ROOT / "intern/angelo_gpu_sim"
        def_dir = ROOT / "intern/angelo_deformable"
        for rel in (
            gpu_dir / "gpu_sim_hip.hip",
            gpu_dir / "gpu_sim_oneapi.cpp",
            gpu_dir / "gpu_sim_plugin_loader.cpp",
            gpu_dir / "gpu_sim_v31_cpu.cpp",
            gpu_dir / "gpu_sim_parallel.hh",
            def_dir / "deformable_hip.hip",
            def_dir / "deformable_oneapi.cpp",
            def_dir / "deformable_plugin_loader.cpp",
        ):
            self.assertTrue(rel.is_file(), f"Missing native v3.1.0 source: {rel}")

        from angelo_agent import deformable_native_ctypes, gpu_sim_native_bridge
        self.assertIn("HIP", gpu_sim_native_bridge.BACKEND_CODES)
        self.assertIn("ONEAPI", gpu_sim_native_bridge.BACKEND_CODES)
        self.assertIn("HIP", deformable_native_ctypes.BACKEND_CODES)
        self.assertIn("ONEAPI", deformable_native_ctypes.BACKEND_CODES)

    def test_pillar2_udim_streaming_tablet_curves_and_dirty_ledger(self):
        tile, ul, vl = pbr_udim_stream.udim_tile_for_uv(2.35, 1.75)
        self.assertEqual(tile, 1013)
        self.assertAlmostEqual(ul, 0.35, places=4)
        self.assertAlmostEqual(vl, 0.75, places=4)

        dyn = pbr_udim_stream.apply_tablet_dynamics(
            0.08, 0.8, 0.5, pressure=0.5, tilt=(0.7, 0.2), is_tablet=True,
        )
        self.assertGreater(dyn["aspect"], 1.1)
        self.assertLess(dyn["radius"], 0.08)

        buf = np.zeros((64, 64, 4), dtype=np.float32)
        rect = pbr_udim_stream.dab_elliptical_tile(
            buf, 0.5, 0.5, (1.0, 0.2, 0.1, 1.0),
            radius=0.12, hardness=0.5, flow=0.9, aspect=dyn["aspect"], angle_rad=dyn["angle_rad"],
        )
        self.assertIsNotNone(rect)
        self.assertGreater(float(buf[..., 3].max()), 0.5)

        # LRU eviction & spill to compressed disk + lazy rehydration (4 MiB budget, two 512x512 RGBA float32 tiles).
        cache = pbr_udim_stream.UdimTileStreamCache(max_bytes=4 * 1024 * 1024)
        try:
            a = np.full((512, 512, 4), 0.25, dtype=np.float32)  # 4 MiB
            b = np.full((512, 512, 4), 0.75, dtype=np.float32)  # triggers spill of a!
            cache.put("img", 1001, a)
            cache.put("img", 1002, b)
            self.assertGreaterEqual(cache.evictions, 1)
            rehydrated = cache.get("img", 1001, 512)
            self.assertIsNotNone(rehydrated)
            self.assertGreaterEqual(cache.rehydrations, 1)
            self.assertTrue(np.allclose(rehydrated, 0.25, atol=1e-4))
        finally:
            cache.clear()

        # Incremental dirty-tile ledger round-trip.
        with tempfile.TemporaryDirectory() as td:
            fps = {1001: "aaa", 1002: "bbb"}
            bake_maps_dirty.save_tile_ledger(td, fps, tile_files={1001: ["a.1001.png"], 1002: ["a.1002.png"]})
            (Path(td) / "a.1001.png").write_bytes(b"png")
            (Path(td) / "a.1002.png").write_bytes(b"png")
            loaded = bake_maps_dirty.load_tile_ledger(td)
            self.assertEqual(loaded["tiles"]["1001"], "aaa")

    def test_pillar3_zero_token_agent_macros_record_parameterize_and_instantiate(self):
        agent_macro_recorder.clear_recorded()
        agent_macro_recorder.begin_turn("s1", prompt="Retopo and bake Hero")
        recorded = agent_macro_recorder.record_verified_call(
            "s1",
            "angelo_scene_program",
            {
                "program": {
                    "mode": "APPLY",
                    "read_set": [{"handle": "obj:abc", "revision": "rev1"}],
                    "write_set": [{"handle": "obj:abc", "revision": "rev1"}],
                    "operations": [
                        {"kind": "quad_retopo", "target": "obj:abc", "parameters": {"target_faces": 4000}},
                        {"kind": "pbr_bake", "target": "obj:abc", "parameters": {"resolution": 4096}},
                    ],
                },
            },
            {"ok": True, "committed": True},
        )
        self.assertTrue(recorded)
        # Read-only calls must NOT be recorded.
        self.assertFalse(agent_macro_recorder.record_verified_call("s1", "angelo_scene_state", {}, {"ok": True}))

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(agent_macro_library, "library_directory", return_value=Path(td)):
                macro = agent_macro_recorder.save_last_sequence_as_macro("Game Asset Prep")
                self.assertTrue(macro["zero_token"])
                pnames = {p["name"] for p in macro["parameters"]}
                self.assertIn("target", pnames)
                self.assertIn("target_faces", pnames)
                self.assertIn("resolution", pnames)

                # Stale revisions stripped; replay binds any new target & parameter values at 0 tokens!
                steps = agent_macro_library.instantiate_macro(
                    macro,
                    param_values={"target_faces": 2500, "resolution": 2048},
                    target_handle="obj:new_asset",
                    target_name="PropCrate",
                )
                self.assertEqual(len(steps), 1)
                prog = steps[0]["program"]
                self.assertNotIn("read_set", prog)
                self.assertEqual(prog["operations"][0]["target"], "obj:new_asset")
                self.assertEqual(prog["operations"][0]["parameters"]["target_faces"], 2500)
                self.assertEqual(prog["operations"][1]["parameters"]["resolution"], 2048)

                listed = agent_macro_library.list_macros()
                self.assertIn("Game Asset Prep", listed)
                agent_macro_library.delete_macro("Game Asset Prep")
                self.assertNotIn("Game Asset Prep", agent_macro_library.list_macros())

        self.assertIn("RUN_MACRO", v30_pipeline_spec.BATCH_STEPS)

    def test_pillar4_automatic_visual_self_qa_detects_all_5_regressions(self):
        # 1. Clean cube passes inverted normals & floating parts.
        v_ok, t_ok = _cube_mesh(center=(0.0, 0.0, 0.5), half=0.5, invert=False)
        self.assertTrue(agent_auto_qa.check_inverted_normals("GoodCube", v_ok, t_ok)["passed"])
        self.assertTrue(agent_auto_qa.check_floating_parts("GoodCube", v_ok, t_ok)["passed"])

        # 2. Inverted-winding cube fails inverted_normals!
        v_inv, t_inv = _cube_mesh(center=(0.0, 0.0, 0.5), half=0.5, invert=True)
        chk_inv = agent_auto_qa.check_inverted_normals("BadCube", v_inv, t_inv)
        self.assertFalse(chk_inv["passed"])
        self.assertLess(chk_inv["measured"]["signed_volume"], 0.0)

        # 3. Floating cube 0.8 m above floor fails floating_parts!
        v_flt, t_flt = _cube_mesh(center=(0.0, 0.0, 1.3), half=0.2)
        chk_flt = agent_auto_qa.check_floating_parts("FloatingPart", v_flt, t_flt, floor_z=0.0)
        self.assertFalse(chk_flt["passed"])
        self.assertGreaterEqual(chk_flt["measured"]["floating_count"], 1)

        # 4. Clipping overlapping cubes fails check_clipping_pair!
        v_a, t_a = _cube_mesh(center=(0.0, 0.0, 0.5), half=0.5)
        v_b, t_b = _cube_mesh(center=(0.25, 0.0, 0.5), half=0.5)
        chk_clip = agent_auto_qa.check_clipping_pair("MeshA", v_a, t_a, "MeshB", v_b, t_b)
        self.assertIsNotNone(chk_clip)
        self.assertFalse(chk_clip["passed"])

        # 5. Stretched / zero-area UVs fail check_stretched_uvs!
        bad_uvs = np.zeros((len(t_ok) * 3, 2), dtype=np.float32)
        chk_uv = agent_auto_qa.check_stretched_uvs("BadUV", v_ok, t_ok, bad_uvs)
        self.assertFalse(chk_uv["passed"])

        # 6. Silhouette drift fails check_silhouette_drift!
        base_views = agent_auto_qa.rasterize_orthographic_views(v_ok, t_ok)
        v_tiny, t_tiny = _cube_mesh(center=(0.0, 0.0, 0.5), half=0.05)
        chk_sil = agent_auto_qa.check_silhouette_drift("ShrunkCube", base_views, v_tiny, t_tiny)
        self.assertIsNotNone(chk_sil)
        self.assertFalse(chk_sil["passed"])

        # 7. SelfChecks reads auto_qa from angelo_scene_program & bounds retry loops!
        sc = self_checks.SelfChecks()
        op = {"tool": "angelo_scene_program", "arguments": {}}
        res = {"ok": True, "auto_qa": {"ok": False, "checks": [chk_inv]}}
        failed = sc.read([op], [res])
        self.assertEqual(failed, [chk_inv["name"]])
        note1 = sc.note(failed)
        self.assertIsNotNone(note1)
        self.assertIn("Recalculate normals outside", note1)
        # Re-emitting identical failure without replied=True is suppressed (no infinite loop!).
        self.assertIsNone(sc.note(failed, replied=False))

    def test_pillar5_windows_and_linux_offline_dictation_sources_and_policy(self):
        self.assertTrue((ROOT / "intern/angelo_dictate/CMakeLists.txt").is_file())
        self.assertTrue((ROOT / "intern/angelo_dictate/angelo_dictate_common.hh").is_file())
        self.assertTrue((ROOT / "intern/angelo_dictate/angelo_dictate_win.cpp").is_file())
        self.assertTrue((ROOT / "intern/angelo_dictate/angelo_dictate_linux.cpp").is_file())
        self.assertIn("windows_on_device_helper", voice.ON_DEVICE_HELPER_MODES)
        self.assertIn("linux_on_device_helper", voice.ON_DEVICE_HELPER_MODES)

        verdict = voice.evaluate_dictation_probe({
            "event": "probe", "platform": "linux", "available": False, "on_device": True,
            "authorized": True, "authorization": "authorized", "locale": "en-US",
            "detail": "model_missing: install a local dictation model",
        })
        self.assertEqual(verdict["status"], "unavailable")
        self.assertIn("model_missing", verdict["reason_fields"].get("detail", ""))

    def test_pillar6_desktop_offload_routes_and_prefs(self):
        srv_src = (ROOT / "scripts/angelo/angelo_server.py").read_text(encoding="utf-8")
        self.assertIn('"/v1/bake-maps": "bake_maps"', srv_src)
        self.assertIn('"/v1/fluid-sim": "fluid_sim"', srv_src)
        self.assertIn('path == "/v1/uploads"', srv_src)
        self.assertIn('len(parts) >= 3 and parts[1] == "files"', srv_src)
        self.assertEqual(server_offload_prefs.normalize_server_url("https://gpu-box:8420/"), "https://gpu-box:8420")
        self.assertEqual(server_offload_prefs.normalize_server_url("http://127.0.0.1:8420/"), "http://127.0.0.1:8420")
        self.assertEqual(
            server_offload_prefs.normalize_server_url("http://gpu-box:8420/", allow_insecure_http=True),
            "http://gpu-box:8420",
        )
        with self.assertRaises(ValueError):
            server_offload_prefs.normalize_server_url("http://gpu-box:8420/")
        with self.assertRaises(ValueError):
            server_offload_prefs.normalize_server_url("file:///etc/passwd")
        from angelo_agent import private_families
        self.assertIn("angelo-offload-", private_families.SCRATCH_PREFIXES)

    def test_pillar7_resource_optimizations_zstd_cow_png_and_rss(self):
        # 1. Scene checkpoint COW vertex deduplication shares identical buffers in memory.
        from types import SimpleNamespace
        fake_bpy = SimpleNamespace(app=SimpleNamespace(handlers=SimpleNamespace(load_post=[], persistent=lambda f: f)))
        fake_mu = SimpleNamespace(Vector=lambda x: x)
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "mathutils": fake_mu}):
            from angelo_agent import scene_checkpoint_ops
            scene_checkpoint_ops.clear_all_checkpoints()
            a = np.arange(3000, dtype=np.float32)
            b = a.copy()
            ia = scene_checkpoint_ops._intern_verts_co(a)
            ib = scene_checkpoint_ops._intern_verts_co(b)
            self.assertIs(ia, ib)
            self.assertFalse(ia.flags.writeable)
            scene_checkpoint_ops.clear_all_checkpoints()

        # 2. Vectorized PNG scanline unfilter matches exact Sub & Up filter math.
        raw_sub = bytes([1, 10, 20, 30, 5, 5, 5, 2, 1, 2, 3, 4, 5, 6])
        rows = unreal_render_io._unfilter_scanlines(raw_sub, 2, 2, 3)
        self.assertEqual(list(rows[0]), [10, 20, 30, 15, 25, 35])
        self.assertEqual(list(rows[1]), [11, 22, 33, 19, 30, 41])

        # 3. Stale Unreal scratch sweeper removes old ang_ue_* dirs and keeps fresh ones.
        with tempfile.TemporaryDirectory() as td:
            old_dir = Path(td) / "ang_ue_old"
            old_dir.mkdir()
            os.utime(old_dir, (1, 1))
            removed = unreal_render_io.sweep_orphaned_scratch_dirs(td, max_age_s=60.0)
            self.assertEqual(removed, 1)
            self.assertFalse(old_dir.exists())

        # 4. SnapshotStore ZSTD codec constant & round-trip (if zstandard installed, else zlib).
        self.assertEqual(snapshot_store.CODEC_ZSTD, 2)
        sample = b"Angelo v3.1.0 snapshot compression test payload! " * 200
        try:
            import zstandard
            comp = zstandard.ZstdCompressor(level=3).compress(sample)
            self.assertEqual(snapshot_store.decode_chunk(comp, snapshot_store.CODEC_ZSTD, len(sample)), sample)
        except ImportError:
            pass

        # 5. Zero-fork native RSS probe returns positive MiB.
        rss = headless_main.self_rss_mb()
        self.assertIsNotNone(rss)
        self.assertGreater(rss, 1.0)

    def test_audit_regressions_v310_security_and_correctness(self):
        # 1. Server upload path confinement & client-supplied _staged_* rejection.
        srv_src = (ROOT / "scripts/angelo/angelo_server.py").read_text(encoding="utf-8")
        self.assertIn('_staged_', srv_src)
        self.assertIn('_sweep_uploads', srv_src)
        from angelo_agent import server_pool_worker
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            job_dir = ws / "job1"
            ws.mkdir(); job_dir.mkdir()
            outside = Path(td) / "secret.blend"
            outside.write_bytes(b"BLENDER")
            with self.assertRaises(server_pool_worker.ServerPoolError):
                server_pool_worker.stage_inline_inputs({"_staged_upload_path": str(outside)}, job_dir)
            uploads = ws / "_uploads"
            uploads.mkdir()
            bad_ext = uploads / "evil.py"
            bad_ext.write_text("print(1)", encoding="utf-8")
            with self.assertRaises(server_pool_worker.ServerPoolError):
                server_pool_worker.stage_inline_inputs(
                    {"_staged_upload_path": str(bad_ext), "_staged_upload_ext": ".py"}, job_dir,
                )
            good_up = uploads / "ok.blend"
            good_up.write_bytes(b"BLENDER-v310")
            staged = server_pool_worker.stage_inline_inputs(
                {"_staged_upload_path": str(good_up), "_staged_upload_ext": ".blend"}, job_dir,
            )
            self.assertTrue((job_dir / staged["input_blend"]).is_file())
            self.assertFalse(good_up.exists())

        # 2. Macro recorder rejects >256 KiB payload steps to prevent RAM bloat.
        from angelo_agent import agent_macro_recorder
        agent_macro_recorder.begin_turn("audit-sess", prompt="test")
        huge = {"operations": [{"kind": "create_primitive", "blob": "x" * 300_000}]}
        self.assertFalse(agent_macro_recorder.record_verified_call(
            "audit-sess", "angelo_scene_program", {"program": huge}, {"committed": True, "ok": True},
        ))

        # 3. Auto-QA hooks unwrap program_result envelope cleanly.
        from angelo_agent import agent_auto_qa_hooks
        names = agent_auto_qa_hooks._collect_delta_object_names(
            {"program_result": {"changes": {"modified": [{"name": "HeroMesh"}]}}}
        )
        self.assertIn("HeroMesh", names)


if __name__ == "__main__":
    unittest.main()
