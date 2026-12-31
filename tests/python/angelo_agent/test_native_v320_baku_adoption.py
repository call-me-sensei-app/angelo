# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side unit tests for all 4 v3.2.0 Baku-adoption pillars (no Blender runtime needed)."""

from __future__ import annotations

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
for _rel in ("scripts/addons_core", "scripts/angelo"):
    _p = str(_REPO_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np

from angelo_agent import (
    action_spatial_clearance,
    agent_auto_qa,
    agent_auto_qa_hooks,
    headless_gpu_probe,
    post_review,
    program_spec,
    script_file_rollback,
    server_agent,
    server_gpu_pool,
    server_pool_worker,
    server_session,
)


def _make_cube(center=(0.0, 0.0, 0.0), half=0.5):
    cx, cy, cz = center
    h = float(half)
    verts = np.array([
        [cx - h, cy - h, cz - h],
        [cx + h, cy - h, cz - h],
        [cx + h, cy + h, cz - h],
        [cx - h, cy + h, cz - h],
        [cx - h, cy - h, cz + h],
        [cx + h, cy - h, cz + h],
        [cx + h, cy + h, cz + h],
        [cx - h, cy + h, cz + h],
    ], dtype=np.float32)
    tris = np.array([
        [0, 2, 1], [0, 3, 2],
        [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4],
        [2, 3, 7], [2, 7, 6],
        [0, 4, 7], [0, 7, 3],
        [1, 2, 6], [1, 6, 5],
    ], dtype=np.int32)
    return verts, tris


class _FakeWarmWorker:
    """Deterministic worker double matching WarmServerWorker's constructor & call() protocol."""

    _seq = 0

    def __init__(self, worker_id, binary, script, workspace_root, **kwargs):
        _FakeWarmWorker._seq += 1
        self.wid = _FakeWarmWorker._seq
        self.worker_id = worker_id
        self.binary = binary
        self.script = script
        self.workspace_root = workspace_root
        self.cpu_only = bool(kwargs.get("cpu_only", False))
        self.shader_cache_dir = kwargs.get("shader_cache_dir")
        self.alive = False
        self.fail_render = bool(kwargs.pop("fail_render", False))
        self.calls = []
        self.saved_payload = b"FAKE_BLEND_V1"

    def start(self):
        self.alive = True

    def rss_mb(self):
        return 42.0

    def close(self):
        self.alive = False

    def call(self, op, *, payload=None, job_id="", job_dir="", timeout=None):
        payload = dict(payload or {})
        self.calls.append((op, payload))
        if op == "session_load":
            raw_in = payload["input_blend"]
            path = raw_in if os.path.isabs(raw_in) else os.path.join(job_dir, raw_in)
            with open(path, "rb") as fh:
                self.saved_payload = fh.read()
            return {"ok": True, "file": path}
        if op == "session_save":
            raw_out = payload.get("output_path") or payload.get("output_blend") or "scene.blend"
            path = raw_out if os.path.isabs(raw_out) else os.path.join(job_dir, raw_out)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(self.saved_payload)
            return {"ok": True, "path": path, "output_path": path}
        if op == "session_reset":
            self.saved_payload = b"FAKE_BLEND_RESET"
            return {"ok": True}
        if op == "session_tool":
            tool = payload.get("tool", "")
            if tool == "angelo_scene_program":
                self.saved_payload = self.saved_payload + b"+mut"
                return {"ok": True, "committed": True}
            if self.fail_render and tool in ("angelo_render_preview", "angelo_view"):
                self.alive = False
                raise RuntimeError("Simulated GPU worker crash (OOM)")
            return {"ok": True, "tool": tool, "worker_id": self.wid}
        if op in ("render_preview", "render_image", "bake_maps"):
            if self.fail_render:
                self.alive = False
                raise RuntimeError("Simulated GPU worker crash (OOM)")
            return {"ok": True, "op": op, "worker_id": self.wid}
        return {"ok": True}


class Pillar1PostAndReferenceGuideTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="angelo_v320_p1_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_validate_post_and_overwrite_refusal(self):
        with self.assertRaises(ValueError):
            post_review.validate_post({"log": {"path": "a.jsonl", "entry": {"k": 1}}}, rollback=True)
        with self.assertRaises(ValueError):
            post_review.validate_post({"preview": {"out": "shot_####.png"}})
        with self.assertRaises(ValueError):
            post_review.validate_post({"preview": {"attach": "giant"}})

        valid = post_review.validate_post({
            "save": "new.blend",
            "preview": {"out": "out.png", "attach": "small"},
            "log": {"path": "log.jsonl", "entry": {"step": 1}},
        })
        self.assertEqual(valid["preview"]["attach"], "small")

        # run_post refuses overwriting an existing .blend and refuses preview.out == reference!
        existing = os.path.join(self.tmp, "exists.blend")
        with open(existing, "wb") as fh:
            fh.write(b"abc")
        r_ov = post_review.run_post({"save": existing}, workspace_root=self.tmp)
        self.assertFalse(r_ov["ok"])
        self.assertEqual(r_ov["failed_step"], "save")

        ref_png = os.path.join(self.tmp, "ref.png")
        with open(ref_png, "wb") as fh:
            fh.write(b"png")
        r_col = post_review.run_post(
            {"preview": {"out": ref_png, "reference": ref_png}},
            workspace_root=self.tmp,
        )
        self.assertFalse(r_col["ok"])
        self.assertEqual(r_col["failed_step"], "preview")

    def test_reference_guide_alignment_offset_ambiguous_ev_and_color(self):
        rng = np.random.default_rng(42)
        h, w = 64, 64
        yy, xx = np.mgrid[0:h, 0:w]
        base = np.zeros((h, w, 4), dtype=np.uint8)
        base[..., 3] = 255
        pattern = (
            ((xx > 14) & (xx < 46) & (yy > 18) & (yy < 48)).astype(np.float32) * 140.0
            + ((xx > 24) & (xx < 36) & (yy > 26) & (yy < 40)).astype(np.float32) * 70.0
            + rng.uniform(0, 12, size=(h, w))
        )
        for c in range(3):
            base[..., c] = np.clip(pattern + 30.0, 0, 255).astype(np.uint8)

        # 1. Identical images -> aligned, ~0 offset, ~0 EV, ~0 MAE.
        g_same = post_review.compute_reference_guide(base, base)
        self.assertEqual(g_same["alignment"], "aligned")
        self.assertEqual(g_same["offset_px"], [0, 0])
        self.assertAlmostEqual(g_same["ev_approx"], 0.0, places=2)
        self.assertAlmostEqual(g_same["mae"], 0.0, places=4)

        # 2. Shifted render by (+8, -6) -> offset_px is correction vector (-8, +6) to match reference!
        shifted = np.roll(np.roll(base, 8, axis=1), -6, axis=0)
        g_shift = post_review.compute_reference_guide(shifted, base)
        self.assertEqual(g_shift["alignment"], "offset")
        self.assertLessEqual(abs(g_shift["offset_px"][0] - (-8)), 1.0)
        self.assertLessEqual(abs(g_shift["offset_px"][1] - 6), 1.0)

        # 3. Uniform flat image -> ambiguous (never invents an offset).
        flat = np.full((h, w, 4), 128, dtype=np.uint8)
        flat[..., 3] = 255
        g_flat = post_review.compute_reference_guide(flat, flat)
        self.assertEqual(g_flat["alignment"], "ambiguous")

        # 4. Brighter + warm render -> negative EV (darken render) & too_warm color cast!
        warm = base.copy().astype(np.float32)
        warm[..., 0] = np.clip(warm[..., 0] * 1.6 + 40.0, 0, 255)
        warm[..., 1] = np.clip(warm[..., 1] * 1.15, 0, 255)
        warm[..., 2] = np.clip(warm[..., 2] * 0.8, 0, 255)
        warm[..., 3] = 255
        g_warm = post_review.compute_reference_guide(warm.astype(np.uint8), base)
        self.assertLess(g_warm["ev_approx"], -0.25)
        self.assertEqual(g_warm["color_cast"]["cue"], "too_warm")
        self.assertGreater(g_warm["color_cast"]["r_delta"] - g_warm["color_cast"]["b_delta"], 0.06)

    def test_run_post_save_and_partial_failure_resilience(self):
        blend_out = os.path.join(self.tmp, "step1.blend")
        log_out = os.path.join(self.tmp, "runs", "iter.jsonl")

        def _fake_save(dest):
            dest.write_bytes(b"BLEND_BYTES")

        # Full success: save + log
        ok_res = post_review.run_post(
            {"save": blend_out, "log": {"path": log_out, "entry": {"iter": 1}}},
            workspace_root=self.tmp,
            save_fn=_fake_save,
        )
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["completed"], ["save", "log"])
        with open(log_out, "r", encoding="utf-8") as fh:
            row = json.loads(fh.readline())
        self.assertEqual(row["entry"]["iter"], 1)

        # Partial failure: save succeeds, preview fails -> completed=['save'], failed_step='preview'
        blend2 = os.path.join(self.tmp, "step2.blend")
        pf_res = post_review.run_post(
            {"save": blend2, "preview": {"views": ["ISO"]}},
            workspace_root=self.tmp,
            save_fn=_fake_save,
            call_view=lambda _req: {"error": "viewport unavailable"},
        )
        self.assertFalse(pf_res["ok"])
        self.assertEqual(pf_res["completed"], ["save"])
        self.assertEqual(pf_res["failed_step"], "preview")
        self.assertTrue(os.path.isfile(blend2))

    def test_program_spec_validates_rollback_and_post(self):
        prog = {
            "mode": "APPLY",
            "operations": [{"kind": "create_object", "parameters": {"type": "EMPTY"}}],
            "rollback": True,
        }
        ok_rb = program_spec.validate_program(prog)
        self.assertTrue(ok_rb["rollback"])
        with self.assertRaises(ValueError):
            program_spec.validate_program({
                **prog,
                "post": {"log": {"path": "x.jsonl", "entry": {"a": 1}}},
            })


class Pillar2GpuPoolAndIdleParkingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="angelo_v320_p2_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_gpu_verdict_survives_worker_replacement(self):
        cache = Path(self.tmp).resolve() / "shaders"
        with tempfile.TemporaryDirectory(dir=self.tmp) as private:
            first = server_pool_worker.worker_environment({"ANGELO_CACHE_DIR": str(cache)}, private)
            self.assertEqual(first.get("ANGELO_GPU_CACHE_DIR"), str(cache / "headless_gpu"))
            self.assertTrue(headless_gpu_probe.write_cached_gpu_verdict(sys.executable, True, environ=first))

        with tempfile.TemporaryDirectory(dir=self.tmp) as private:
            second = server_pool_worker.worker_environment({}, private, shader_cache_dir=cache)
            self.assertNotEqual(first["HOME"], second["HOME"])
            self.assertEqual(headless_gpu_probe.read_cached_gpu_verdict(sys.executable, environ=second), (True, ""))

    def test_shader_cache_env_and_gpu_tool_routing(self):
        env = server_gpu_pool.configure_shader_cache_env({}, os.path.join(self.tmp, "shaders"))
        for key in (
            "OPTIX_CACHE_PATH",
            "CUDA_CACHE_PATH",
            "__GL_SHADER_DISK_CACHE_PATH",
            "MESA_SHADER_CACHE_DIR",
            "ANGELO_METAL_BINARY_ARCHIVE_DIR",
            "ANGELO_GPU_CACHE_DIR",
            "ANGELO_CACHE_DIR",
        ):
            self.assertIn(key, env)
            self.assertTrue(os.path.isdir(env[key]))

        self.assertTrue(server_gpu_pool.is_gpu_routed_tool("angelo_render_preview", {}))
        self.assertTrue(server_gpu_pool.is_gpu_routed_tool("angelo_view", {"shading": "RENDERED"}))
        self.assertFalse(server_gpu_pool.is_gpu_routed_tool("angelo_view", {"shading": "SOLID"}))
        self.assertFalse(server_gpu_pool.is_gpu_routed_tool("angelo_render_preview", {"device": "CPU"}))
        self.assertFalse(server_gpu_pool.is_gpu_routed_tool("angelo_scene_program", {}))

    def test_gpu_pool_reuse_lru_eviction_and_crash_isolation(self):
        created = []

        def factory(worker_id, binary, script, workspace_root, **kwargs):
            w = _FakeWarmWorker(worker_id, binary, script, workspace_root, fail_render=(len(created) == 0), **kwargs)
            created.append(w)
            return w

        pool = server_gpu_pool.GpuRenderPool(
            binary="/fake/Angelo",
            workspace_root=self.tmp,
            worker_factory=factory,
            gpu_slots=2,
            max_gpu_sessions=2,
            shader_cache_dir=os.path.join(self.tmp, "cache"),
        )
        blend_a = os.path.join(self.tmp, "a.blend")
        blend_b = os.path.join(self.tmp, "b.blend")
        blend_c = os.path.join(self.tmp, "c.blend")
        for p, data in ((blend_a, b"SCENE_A"), (blend_b, b"SCENE_B"), (blend_c, b"SCENE_C")):
            with open(p, "wb") as fh:
                fh.write(data)
        dig_a = hashlib.sha256(b"SCENE_A").hexdigest()
        dig_b = hashlib.sha256(b"SCENE_B").hexdigest()
        dig_c = hashlib.sha256(b"SCENE_C").hexdigest()

        # 1. Crash on worker #1 raises GpuWorkerError with author_intact=True and evicts it.
        with self.assertRaises(server_gpu_pool.GpuWorkerError) as ctx:
            pool.execute("sA", "angelo_render_preview", {}, scene_blend_path=blend_a, scene_digest=dig_a, job_dir=self.tmp)
        self.assertEqual(ctx.exception.code, "GPU_WORKER_FAILED")
        self.assertTrue(ctx.exception.author_intact)
        self.assertFalse(created[0].alive)

        # 2. Retry spawns fresh worker #2, succeeds, and reuses loaded scene on identical digest.
        r1 = pool.execute("sA", "angelo_render_preview", {}, scene_blend_path=blend_a, scene_digest=dig_a, job_dir=self.tmp)
        self.assertFalse(r1["gpu_scene_reused"])
        self.assertTrue(r1["gpu_isolated"])
        r2 = pool.execute("sA", "angelo_render_preview", {}, scene_blend_path=blend_a, scene_digest=dig_a, job_dir=self.tmp)
        self.assertTrue(r2["gpu_scene_reused"])

        # 3. Loading sB and sC evicts LRU replica sA (max_gpu_sessions=2).
        pool.execute("sB", "angelo_render_preview", {}, scene_blend_path=blend_b, scene_digest=dig_b, job_dir=self.tmp)
        pool.execute("sC", "angelo_render_preview", {}, scene_blend_path=blend_c, scene_digest=dig_c, job_dir=self.tmp)
        h = pool.health()
        self.assertEqual(h["warm_gpu_workers"], 2)
        self.assertGreaterEqual(h["lru_evictions"], 1)
        self.assertGreaterEqual(h["crashes_isolated"], 1)
        pool.close()

    def test_session_park_zero_wake_status_and_sha256_tamper_refusal(self):
        gpu_pool = server_gpu_pool.GpuRenderPool(
            binary="/fake/Angelo",
            workspace_root=self.tmp,
            worker_factory=_FakeWarmWorker,
            gpu_slots=1,
            max_gpu_sessions=2,
            shader_cache_dir=os.path.join(self.tmp, "sh"),
        )
        sess = server_session.HeadlessSession(
            "sess1",
            binary="/fake/Angelo",
            workspace_root=self.tmp,
            enable_agent=False,
            enable_preview=False,
            worker_factory=_FakeWarmWorker,
            cpu_only=True,
            gpu_pool=gpu_pool,
            park_root=os.path.join(self.tmp, "parked"),
        )
        try:
            sess.start()
            # Author mutation runs on CPU-only worker; render routes to GPU worker!
            self.assertTrue(sess.worker.cpu_only)
            res_mut = sess.run_tool("angelo_scene_program", {"operations": []})
            self.assertTrue(res_mut["ok"])
            res_ren = sess.run_tool("angelo_render_preview", {"width": 128})
            self.assertTrue(res_ren["ok"])
            self.assertTrue(res_ren["gpu_isolated"])

            # Park session: writes checkpoint + manifest, tears down worker.
            park_info = sess.park()
            self.assertEqual(park_info["state"], "parked")
            self.assertEqual(len(park_info["sha256"]), 64)
            self.assertIsNone(sess.worker)

            # Status check while parked MUST NOT wake worker.
            st = sess.status()
            self.assertEqual(st["state"], "parked")
            self.assertIsNone(sess.worker)

            # Wake verifies SHA-256 and reloads.
            woke = sess.wake()
            self.assertEqual(woke["state"], "running")
            self.assertIsNotNone(sess.worker)

            # Park again, tamper checkpoint bytes -> wake MUST refuse!
            sess.park()
            ckpt = sess._park_dir() / "checkpoint.blend"
            with open(ckpt, "ab") as fh:
                fh.write(b"TAMPERED")
            with self.assertRaises(RuntimeError) as ctx:
                sess.wake()
            self.assertIn("digest mismatch", str(ctx.exception))
        finally:
            sess.close()
            gpu_pool.close()

    def test_server_idle_auto_park_and_ttl_eviction(self):
        srv = server_agent.HeadlessSessionManager(
            binary="/fake/Angelo",
            workspace_root=self.tmp,
            session_idle_seconds=0.0,  # Disable background timer thread; drive reap_idle deterministically!
            worker_factory=_FakeWarmWorker,
            allow_agent=False,
            cpu_author=True,
            park_on_idle=True,
            parked_ttl_seconds=10.0,
            max_parked_bytes=1024 * 1024,
        )
        try:
            srv.session_idle_seconds = 5.0
            sess = srv.create(agent=False, preview=False)
            sid = sess.session_id
            # Simulate 6s idle -> reap_idle auto-parks instead of closing!
            srv.reap_idle(now=time.monotonic() + 6.0, now_wall=time.time() + 6.0)
            st = srv.get(sid).status()
            self.assertEqual(st["state"], "parked")
            # Simulate 15s later (> parked_ttl_seconds=10s) -> reap_idle evicts parked checkpoint!
            evicted = srv.reap_idle(now=time.monotonic() + 25.0, now_wall=time.time() + 25.0)
            self.assertGreaterEqual(evicted, 1)
            self.assertEqual(srv.health()["active_sessions"], 0)
        finally:
            srv.close()


class Pillar3ClearanceAndBaselineDiffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="angelo_v320_p3_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_clearance_states_and_multiframe_sweep(self):
        self.assertEqual(action_spatial_clearance.classify_clearance_state(0.0, True), "INTERSECTING")
        self.assertEqual(action_spatial_clearance.classify_clearance_state(0.0002, False), "CONTACT")
        self.assertEqual(action_spatial_clearance.classify_clearance_state(0.003, False), "NEAR_GAP")
        self.assertEqual(action_spatial_clearance.classify_clearance_state(0.05, False), "DISJOINT")

        v_static, t_static = _make_cube((0.0, 0.0, 0.0), half=0.5)

        def provider(frame):
            xs = {1: 1.2, 2: 1.002, 3: 0.6}
            v_mov, t_mov = _make_cube((xs[frame], 0.0, 0.0), half=0.5)
            return [("StaticBox", v_static, t_static, "MovingBox", v_mov, t_mov)]

        res = action_spatial_clearance.measure_clearance_frames(
            provider, [1, 2, 3], static_names=("StaticBox",),
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["failing_frames"], [3])
        self.assertEqual(res["worst_frame"], 3)
        self.assertEqual(res["worst_state"], "INTERSECTING")
        self.assertEqual(res["per_frame"][0]["pairs"][0]["state"], "DISJOINT")
        self.assertEqual(res["per_frame"][1]["pairs"][0]["state"], "NEAR_GAP")

    def test_qa_baseline_save_load_diff_allowlist_and_worsening(self):
        base_report = {
            "ok": False,
            "checks": [
                {"name": "auto_qa:uv_quality:HairA", "passed": False, "severity": "warn",
                 "measured": {"p95_stretch": 4.0, "flipped_uv_ratio": 0.0, "zero_area_uv_ratio": 0.0}},
                {"name": "auto_qa:floating_parts:Badge", "passed": False, "severity": "warn",
                 "measured": {"floating_count": 1}},
            ],
            "issues": [],
        }
        base = agent_auto_qa.capture_qa_baseline(base_report, meta={"commit": "abc"})
        bpath = os.path.join(self.tmp, "qa_baseline.json")
        agent_auto_qa.save_qa_baseline(bpath, base)
        loaded = agent_auto_qa.load_qa_baseline(bpath)

        d_same = agent_auto_qa.diff_qa_report(base_report, loaded)
        self.assertTrue(d_same["ok"])
        self.assertEqual(d_same["unchanged_suppressed"], 2)

        new_report = {
            "ok": False,
            "checks": [
                {"name": "auto_qa:uv_quality:HairA", "passed": False, "severity": "warn",
                 "measured": {"p95_stretch": 6.0, "flipped_uv_ratio": 0.0, "zero_area_uv_ratio": 0.0}},
                {"name": "auto_qa:clipping:Arm:Torso", "passed": False, "severity": "warn",
                 "measured": {"max_depth_m": 0.03}},
            ],
        }
        d_reg = agent_auto_qa.diff_qa_report(new_report, loaded)
        self.assertFalse(d_reg["ok"])
        self.assertEqual(d_reg["new_count"], 1)
        self.assertEqual(d_reg["worsened_count"], 1)
        self.assertEqual(d_reg["resolved_count"], 1)

        d_allow = agent_auto_qa.diff_qa_report(new_report, loaded, allowlist=["Hair*", "auto_qa:clipping:*"])
        self.assertTrue(d_allow["ok"])
        self.assertEqual(d_allow["allowlisted_suppressed"], 2)

        agent_auto_qa_hooks.set_qa_baseline("s_test", loaded, allowlist=["Hair*"])
        self.assertIsNotNone(agent_auto_qa_hooks.get_qa_baseline("s_test"))
        agent_auto_qa_hooks.clear("s_test")
        self.assertIsNone(agent_auto_qa_hooks.get_qa_baseline("s_test"))


class Pillar4FileRollbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="angelo_v320_p4_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_python_file_txn_restore_remove_and_changed_outside(self):
        existing = os.path.join(self.tmp, "existing.txt")
        created = os.path.join(self.tmp, "created.txt")
        ext_edited = os.path.join(self.tmp, "external.txt")
        with open(existing, "wb") as fh:
            fh.write(b"ORIGINAL_DATA")
        with open(ext_edited, "wb") as fh:
            fh.write(b"BEFORE_SCRIPT")

        txn = script_file_rollback.PythonFileTxn(max_bytes=1024 * 1024, backup_root=self.tmp)
        txn.before_write(existing)
        with open(existing, "wb") as fh:
            fh.write(b"OVERWRITTEN_BY_SCRIPT")

        txn.before_write(created)
        with open(created, "wb") as fh:
            fh.write(b"NEW_TEMP_FILE")

        txn.before_write(ext_edited)
        with open(ext_edited, "wb") as fh:
            fh.write(b"SCRIPT_VERSION")

        txn.freeze()
        with open(ext_edited, "wb") as fh:
            fh.write(b"USER_SAVED_OUTSIDE")

        receipt = txn.rollback()
        self.assertIn(os.path.abspath(existing), receipt["restored"])
        self.assertIn(os.path.abspath(created), receipt["removed_created"])
        self.assertIn(os.path.abspath(ext_edited), receipt["changed_outside"])

        with open(existing, "rb") as fh:
            self.assertEqual(fh.read(), b"ORIGINAL_DATA")
        self.assertFalse(os.path.exists(created))
        with open(ext_edited, "rb") as fh:
            self.assertEqual(fh.read(), b"USER_SAVED_OUTSIDE")

    def test_python_file_txn_fail_closed_max_bytes(self):
        big = os.path.join(self.tmp, "big.bin")
        with open(big, "wb") as fh:
            fh.write(b"x" * 2048)
        txn = script_file_rollback.PythonFileTxn(max_bytes=512, backup_root=self.tmp)
        try:
            with self.assertRaises(PermissionError):
                txn.before_write(big)
        finally:
            txn.commit()


class AuditFixesAndUiUxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="angelo_v320_ux_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_post_security_dotfiles_log_suffix_and_no_cwd_fallback(self):
        with self.assertRaises(ValueError):
            post_review.resolve_workspace_root(None, controller=None)
        with self.assertRaises(ValueError):
            post_review.validate_post({"log": {"path": "bad.py", "entry": {"x": 1}}})
        with self.assertRaises(ValueError):
            post_review.validate_post({"preview": {"target": "A", "targets": ["B"]}})
        with self.assertRaises(ValueError):
            post_review.validate_post({"preview": {"compare": "INVALID"}})

        r_dot = post_review.run_post({"save": ".hidden.blend"}, workspace_root=self.tmp)
        self.assertFalse(r_dot["ok"])
        self.assertEqual(r_dot["failed_step"], "save")

        r_dir_dot = post_review.run_post({"log": {"path": ".git/run.jsonl"}}, workspace_root=self.tmp)
        self.assertFalse(r_dir_dot["ok"])
        self.assertEqual(r_dir_dot["failed_step"], "log")

        from angelo_agent.view_png import encode_png
        big_img = np.full((640, 800, 4), 180, dtype=np.uint8)
        big_png = encode_png(big_img, 800, 640, bottom_up=False)
        res = post_review.run_post(
            {"preview": {"views": ["ISO"], "attach": "small", "out": "prev.png"}},
            workspace_root=self.tmp,
            call_view=lambda _req: {"png_bytes": big_png},
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["preview"]["attached"])
        self.assertLessEqual(max(res["preview"]["attached_size"]), 512)

    def test_on_demand_tool_lookup_schema_and_guidance(self):
        from angelo_agent import plan_schema
        looked = plan_schema.lookup("TOOLS", ["angelo_scene_program", "angelo_execute_python"])
        self.assertIn("POST_ROLLBACK", looked.get("guidance", {}))
        by_name = {t["name"]: t for t in looked["tools"]}
        for tname in ("angelo_scene_program", "angelo_execute_python"):
            post_props = by_name[tname]["input_schema"]["properties"]["post"]["properties"]
            self.assertIn("save", post_props)
            self.assertIn("preview", post_props)
            self.assertIn("log", post_props)

    def test_activity_text_approvals_receipts_and_chat_changes(self):
        from angelo_agent import activity_text, approvals, chat_changes, chat_rows_v320, chat_titles, script_errors

        for raw, expected_sub in (
            ("ValueError: [RNA_LINKED] Cannot modify linked datablock 'Hero'", "linked library asset"),
            ("ValueError: [RNA_DRIVEN] Property is controlled by a driver", "driver"),
            ("ValueError: [RNA_VALUE] Non-finite NaN", "invalid number"),
            ("ValueError: [RNA_RANGE] Out of range", "outside the allowed range"),
            ("AttributeError: [RNA_TYPO] Did you mean 'location'?", "misspelled"),
            ("GPU_WORKER_FAILED: worker exited", "gpu render worker"),
        ):
            headline = activity_text.friendly_error(raw)
            self.assertIn(expected_sub, headline.lower())
            self.assertNotIn("RNA_", headline)
            self.assertNotIn("GPU_WORKER_FAILED", headline)

        dry_msg = {
            "role": "activity", "tool": "angelo_scene_program", "status": "completed",
            "arguments": {"mode": "APPLY", "rollback": True},
            "result": {
                "status": "rolled_back", "dry_run": True, "rolled_back": True, "scene_changed": False,
                "changes": {"added": [{"name": "Temp", "type": "MESH"}], "removed": [], "modified": []},
            },
        }
        self.assertEqual(activity_text.step_status(dry_msg), "dry_run")
        self.assertEqual(activity_text.status_label("dry_run"), "Dry-run")
        self.assertIn("dry-run", chat_titles.tool_title(dry_msg).lower())
        gtitle = activity_text.group_title([dry_msg], live=False)
        self.assertNotIn("Made", gtitle)
        self.assertIsNone(chat_changes.scene_change_report(dry_msg["result"]))
        self.assertEqual(chat_changes.change_counts([dry_msg]), (0, 0, 0))

        post_msg = {
            "role": "activity", "tool": "angelo_scene_program", "status": "completed",
            "result": {
                "status": "committed",
                "post": {
                    "ok": False, "completed": ["save"],
                    "save": {"path": "/ws/shot_01.blend", "bytes": 120},
                    "error": "preview failed",
                },
            },
        }
        self.assertEqual(activity_text.step_status(post_msg), "warnings")
        frep = chat_changes.file_report(post_msg["result"])
        self.assertEqual(frep["written"], ["/ws/shot_01.blend"])
        rec = chat_rows_v320.activity_receipt(post_msg["result"])
        self.assertIn("shot_01.blend", rec["text"])
        self.assertIn("warning", rec["text"].lower())

        prog_dry = approvals.approval_message("angelo_scene_program", {
            "mode": "APPLY", "rollback": True,
            "operations": [{"kind": "create_object", "target": None, "parameters": {"type": "EMPTY"}}],
        })
        self.assertIn("Dry-run probe", prog_dry["title"])
        self.assertIn("Nothing changes", prog_dry["warning"])

        prog_post = approvals.approval_message("angelo_scene_program", {
            "mode": "APPLY",
            "operations": [{"kind": "create_object", "target": None, "parameters": {"type": "EMPTY"}}],
            "post": {"save": "v2.blend", "log": {"path": "notes.jsonl"}},
        })
        self.assertIn("After commit:", prog_post["body"])
        self.assertIn("v2.blend", prog_post["body"])
        self.assertIn("notes.jsonl", prog_post["body"])

        err_res = script_errors.apply_file_rollback(
            {"script_error": True, "error": "RuntimeError: boom", "main_data_restored": True},
            {"restored": ["/ws/a.txt"], "removed_created": [], "changed_outside": [], "failed": []},
        )
        self.assertTrue(err_res["external_effects_restored"])
        nview = activity_text.notice_view({"text": script_errors.row(err_res)["text"]})
        self.assertIsNotNone(nview)
        self.assertIn("modified files were put back", nview["headline"].lower())

    def test_gpu_pool_concurrent_serialization_and_busy_reap_safety(self):
        import threading
        created = []
        gate = threading.Event()
        entered = threading.Event()

        class _SlowWorker(_FakeWarmWorker):
            def call(self, op, *, payload=None, job_id="", job_dir="", timeout=None):
                if op == "session_tool":
                    entered.set()
                    gate.wait(timeout=2.0)
                return super().call(op, payload=payload, job_id=job_id, job_dir=job_dir, timeout=timeout)

        def factory(worker_id, binary, script, workspace_root, **kwargs):
            w = _SlowWorker(worker_id, binary, script, workspace_root, **kwargs)
            created.append(w)
            return w

        pool = server_gpu_pool.GpuRenderPool(
            binary="/fake/Angelo", workspace_root=self.tmp, worker_factory=factory,
            gpu_slots=2, max_gpu_sessions=2, shader_cache_dir=os.path.join(self.tmp, "sc"),
        )
        blend_a = os.path.join(self.tmp, "same.blend")
        with open(blend_a, "wb") as fh:
            fh.write(b"SAME_SCENE")
        dig_a = hashlib.sha256(b"SAME_SCENE").hexdigest()

        results = []
        def _run():
            results.append(pool.execute(
                "sA", "angelo_render_preview", {}, scene_blend_path=blend_a, scene_digest=dig_a, job_dir=self.tmp,
            ))

        t1 = threading.Thread(target=_run)
        t2 = threading.Thread(target=_run)
        t1.start()
        self.assertTrue(entered.wait(timeout=2.0))
        t2.start()
        time.sleep(0.05)
        gate.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        pool.close()

        self.assertEqual(len(created), 1)
        self.assertEqual(len(results), 2)
        self.assertEqual(sum(1 for r in results if r.get("gpu_scene_reused")), 1)
        load_calls = [c for c in created[0].calls if c[0] == "session_load"]
        self.assertEqual(len(load_calls), 1)

        srv = server_agent.HeadlessSessionManager(
            binary="/fake/Angelo", workspace_root=self.tmp, session_idle_seconds=0.0,
            worker_factory=_FakeWarmWorker, allow_agent=False, cpu_author=True, park_on_idle=True,
        )
        try:
            srv.session_idle_seconds = 1.0
            sess = srv.create(agent=False, preview=False)
            sess._begin_op()
            try:
                srv.reap_idle(now=time.monotonic() + 10.0, now_wall=time.time() + 10.0)
                self.assertFalse(sess._closed)
                self.assertFalse(sess.parked)
            finally:
                sess._end_op()
            sess.park()
            self.assertIsNone(sess.scene_state_if_awake())
            self.assertTrue(sess.parked)
            self.assertIsNone(sess.worker)
        finally:
            srv.close()

    def test_self_checks_baseline_suppression_and_compute_server_section(self):
        from angelo_agent import providers_page_compute, rna_guard_prefs, self_checks

        sc = self_checks.SelfChecks()
        failed_names = sc.read(
            [{"tool": "angelo_scene_program", "arguments": {"mode": "APPLY"}}],
            [{
                "status": "committed",
                "auto_qa": {
                    "ok": False,
                    "checks": [{"name": "auto_qa:uv_quality:OldMesh", "passed": False}],
                    "issues": [{"name": "auto_qa:uv_quality:OldMesh", "passed": False}],
                    "baseline_diff": {"ok": True, "regressions": [], "unchanged_suppressed": 1},
                },
            }],
        )
        self.assertEqual(failed_names, [])
        self.assertEqual(sc.open, {})

        sec = providers_page_compute.compute_server_section()
        self.assertIn("Compute server", sec["title"])
        self.assertEqual(len(sec["rows"]), 1)

        old = os.environ.get("ANGELO_STRICT_RNA")
        try:
            os.environ["ANGELO_STRICT_RNA"] = "0"
            self.assertFalse(rna_guard_prefs.strict_rna_enabled())
            os.environ["ANGELO_STRICT_RNA"] = "1"
            self.assertTrue(rna_guard_prefs.strict_rna_enabled())
        finally:
            if old is None:
                os.environ.pop("ANGELO_STRICT_RNA", None)
            else:
                os.environ["ANGELO_STRICT_RNA"] = old


if __name__ == "__main__":
    unittest.main()
