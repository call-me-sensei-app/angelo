# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for angelo-server CMake/Docker artifacts, warm pool, HTTP routes & path confinement."""

import suite_isolation  # noqa: F401

import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))

import angelo_server  # noqa: E402
import angelo_server_mcp  # noqa: E402
from angelo_agent import (  # noqa: E402
    server_pool,
    server_session,
    server_worker,
    server_worker_ops,
    server_worker_session,
)


class FakeWorker:
    def __init__(self, worker_id, binary, script, workspace_root, allowed_input_roots=(),
                 ready_timeout=10.0, max_jobs=2):
        self.worker_id = worker_id
        self.max_jobs = max_jobs
        self.jobs_handled = 0
        self.alive = True
        self.calls = []

    def start(self):
        return {"pid": 10000 + self.worker_id, "ops": ["scene_program", "cloth_sim", "blockout_render", "batch_rig_export"]}

    def needs_recycle(self):
        return not self.alive or (self.max_jobs > 0 and self.jobs_handled >= self.max_jobs)

    def call(self, op, payload=None, job_id="", job_dir="", timeout=10.0):
        self.jobs_handled += 1
        self.calls.append((op, job_id, job_dir, dict(payload or {})))
        if payload and payload.get("crash_worker"):
            self.alive = False
        return {"ok": True, "op": op, "result": {"worker": self.worker_id, "job_dir": job_dir}}

    def close(self):
        self.alive = False


class AngeloServerHostTests(unittest.TestCase):
    def test_cmake_and_docker_configs_present_and_clean(self):
        files = [
            ROOT / "build_files/cmake/config/angelo_server_cpu.cmake",
            ROOT / "build_files/cmake/config/angelo_server_gpu.cmake",
            ROOT / "build_files/docker/angelo-server/Dockerfile.cpu",
            ROOT / "build_files/docker/angelo-server/Dockerfile.gpu",
            ROOT / "build_files/docker/angelo-server/docker-compose.yml",
            ROOT / "build_files/docker/angelo-server/README.md",
            ROOT / "scripts/angelo/angelo_server.py",
            ROOT / "scripts/angelo/angelo_server_entrypoint.sh",
            ROOT / "scripts/angelo/build_server_linux.sh",
        ]
        for f in files:
            self.assertTrue(f.is_file(), f"Missing server artifact: {f}")
        cpu_cmake = files[0].read_text(encoding="utf-8")
        gpu_cmake = files[1].read_text(encoding="utf-8")
        self.assertIn("WITH_HEADLESS", cpu_cmake)
        self.assertIn("WITH_OPENGL_BACKEND", cpu_cmake)
        self.assertIn("WITH_CYCLES_DEVICE_CUDA", gpu_cmake)
        self.assertIn("WITH_OPENGL_BACKEND", gpu_cmake)

    def test_path_confinement_blocks_escapes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            job_dir = root / "job-1"
            allowed = root / "inputs"
            job_dir.mkdir()
            allowed.mkdir()
            in_ok = allowed / "char.blend"
            in_ok.write_text("dummy", encoding="utf-8")

            out_ok = server_worker.confine_output_path("sub/out.glb", job_dir, "default.glb")
            self.assertTrue(out_ok.is_relative_to(job_dir.resolve()))
            with self.assertRaises(ValueError):
                server_worker.confine_output_path("../../escape.glb", job_dir, "default.glb")
            with self.assertRaises(ValueError):
                server_worker.confine_output_path("/tmp/outside_escape.glb", job_dir, "default.glb")

            self.assertEqual(server_worker.confine_input_path(str(in_ok), job_dir, [allowed]), in_ok.resolve())
            with self.assertRaises(ValueError):
                server_worker.confine_input_path(str(root / "secret.blend"), job_dir, [allowed])

    def test_session_views_have_a_store_that_outlives_the_worker(self):
        with tempfile.TemporaryDirectory() as td:
            job_dir = Path(td).resolve() / "job-view"

            def open_store():
                host = server_worker.ServerWorkerHost(None, None, job_dir.parent, (), stateful=True)
                return host.observation_store(str(job_dir))

            view = open_store().new_observation("front", data=b"\x89PNG\r\n\x1a\n")
            path = open_store().checked_path(view)
            self.assertTrue(path.is_relative_to(job_dir))
            self.assertEqual(path.read_bytes(), b"\x89PNG\r\n\x1a\n")

    def test_a_scene_program_preview_is_returned_once(self):
        with tempfile.TemporaryDirectory() as td:
            job_dir = Path(td).resolve() / "job-preview"
            host = server_worker.ServerWorkerHost(None, None, job_dir.parent, (), stateful=True)
            store = host.observation_store(str(job_dir))
            view = store.new_observation("front", data=b"\x89PNG\r\n\x1a\n")
            result = {"post": {"preview": {"attached": True, "path": view["path"], "views": [view]}}}
            server_worker_session._collect_confined_images(result, store, [job_dir])
            self.assertEqual(result["images_b64"], ["iVBORw0KGgo="])

    def test_downscaled_post_preview_attaches_only_small_view(self):
        import base64
        with tempfile.TemporaryDirectory() as td:
            job_dir = Path(td).resolve() / "job-small"
            host = server_worker.ServerWorkerHost(None, None, job_dir.parent, (), stateful=True)
            store = host.observation_store(str(job_dir))
            full_path = job_dir / "full_preview.png"
            full_path.write_bytes(b"\x89PNG\r\n\x1a\nFULL")
            small = store.new_observation("small", data=b"\x89PNG\r\n\x1a\nSM")
            result = {"post": {"preview": {"attached": True, "path": str(full_path), "views": [small]}}}
            server_worker_session._collect_confined_images(result, store, [job_dir])
            expected_small = base64.b64encode(b"\x89PNG\r\n\x1a\nSM").decode("ascii")
            self.assertEqual(result["images_b64"], [expected_small])
            self.assertTrue(full_path.is_file())

            # Fallback to post.preview.path when no observation views were carried.
            fallback = {"post": {"preview": {"attached": True, "path": str(full_path)}}}
            server_worker_session._collect_confined_images(fallback, store, [job_dir])
            expected_full = base64.b64encode(b"\x89PNG\r\n\x1a\nFULL").decode("ascii")
            self.assertEqual(fallback["images_b64"], [expected_full])

    def test_stateless_scene_program_post_preview_uses_uuid_store_and_collects_images(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from angelo_agent import native_programs, post_review, program_context, program_run

        class _FakeJob:
            id = "job-1"
            ready_to_commit = True
            closed = False
            result = None

            def poll(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            job_dir = Path(td).resolve() / "job-stateless"
            job_dir.mkdir()
            fake_bpy = SimpleNamespace(context=SimpleNamespace(scene=SimpleNamespace(objects=[])))

            def _fake_run_post(post_spec, *, window=None, workspace_root=None, references=None, alias_map=None):
                view = references.new_observation("iso", data=b"\x89PNG\r\n\x1a\n")
                return {
                    "ok": True,
                    "completed": ["preview"],
                    "preview": {"attached": True, "path": view["path"], "views": [view]},
                }

            payload = {
                "program": {
                    "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}],
                    "post": {"preview": {"views": ["ISO"], "attach": "small", "shading": "RENDERED"}},
                },
            }
            with patch.object(native_programs, "begin", return_value=_FakeJob()), \
                 patch.object(program_context, "settle"), \
                 patch.object(native_programs, "commit_job", return_value={"status": "committed", "success": True}), \
                 patch.object(program_run, "extract_created_aliases", return_value={}), \
                 patch.object(post_review, "run_post", side_effect=_fake_run_post):
                out = server_worker_ops.op_scene_program(fake_bpy, None, payload, job_dir, ())

            self.assertEqual(out["images_b64"], ["iVBORw0KGgo="])
            self.assertEqual(out["png_b64"], "iVBORw0KGgo=")
            self.assertEqual(out["post"]["preview"]["views"][0]["png_b64"], "iVBORw0KGgo=")

    def test_mcp_and_codex_extract_nested_images_without_duplicates(self):
        envelope = {
            "ok": True,
            "op": "session_tool",
            "result": {
                "views": [{"id": "v1", "png_b64": "AAA"}, {"id": "v2", "png_b64": "BBB"}],
                "png_b64": "AAA",
                "images_b64": ["AAA", "BBB"],
            },
        }
        cleaned, mcp_imgs = angelo_server_mcp._extract_images(envelope)
        self.assertEqual(mcp_imgs, ["AAA", "BBB"])
        self.assertNotIn("png_b64", json.dumps(cleaned))
        self.assertNotIn("images_b64", json.dumps(cleaned))

        codex = server_session.tool_result_to_codex_content(envelope)
        self.assertTrue(codex["success"])
        items = codex["contentItems"]
        self.assertEqual(items[0]["type"], "inputText")
        self.assertNotIn("png_b64", items[0]["text"])
        self.assertNotIn("images_b64", items[0]["text"])
        self.assertEqual(
            [it["imageUrl"] for it in items[1:]],
            ["data:image/png;base64,AAA", "data:image/png;base64,BBB"],
        )

    def test_detect_render_engines_uses_gpu_backend_preference_when_build_options_lack_flags(self):
        from types import SimpleNamespace
        fake_gpu_bpy = SimpleNamespace(
            app=SimpleNamespace(build_options=SimpleNamespace()),
            context=SimpleNamespace(preferences=SimpleNamespace(system=SimpleNamespace(gpu_backend="METAL"))),
        )
        self.assertIn("BLENDER_EEVEE", server_worker._detect_render_engines(fake_gpu_bpy, environ={}))
        self.assertEqual(server_worker._detect_render_engines(fake_gpu_bpy, environ={"ANGELO_CPU_ONLY": "1"}), ["CYCLES"])

        fake_cpu_bpy = SimpleNamespace(
            app=SimpleNamespace(build_options=SimpleNamespace()),
            context=SimpleNamespace(preferences=SimpleNamespace(system=SimpleNamespace(gpu_backend=""))),
        )
        self.assertEqual(server_worker._detect_render_engines(fake_cpu_bpy, environ={}), ["CYCLES"])

    def test_warm_pool_recycle_and_http_routes(self):
        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            pool = server_pool.ServerWorkerPool(
                binary=fake_bin, workers=2, workspace_root=Path(td) / "jobs",
                max_jobs_per_worker=1, worker_factory=FakeWorker,
            )
            health = pool.start()
            self.assertEqual(health["status"], "ready")
            self.assertEqual(health["workers_alive"], 2)

            httpd = angelo_server.AngeloHTTPServer(("127.0.0.1", 0), pool, auth_token="secret-tok")
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            port = httpd.server_address[1]
            try:
                # /health is unauthenticated for k8s/docker readiness
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(json.loads(resp.read())["workers_alive"], 2)

                # Protected endpoints reject missing Bearer token
                req_noauth = urllib.request.Request(
                    f"http://127.0.0.1:{port}/v1/scene-program",
                    data=b"{}", method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_noauth, timeout=3)
                self.assertEqual(ctx.exception.code, 401)

                # Authenticated POST across routes succeeds and recycles after 1 job cleanly
                for route in ("/v1/scene-program", "/v1/cloth-sim", "/v1/blockout-render", "/v1/batch-rig-export", "/v1/mesh-to-hair"):
                    body = json.dumps({"sample": True}).encode("utf-8")
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}{route}",
                        data=body,
                        method="POST",
                        headers={
                            "Content-Type": "application/json",
                            "Authorization": "Bearer secret-tok",
                        },
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        data = json.loads(resp.read())
                        self.assertTrue(data["ok"])
            finally:
                httpd.shutdown()
                httpd.server_close()
                pool.close()

    def test_memory_limit_flag_and_memory_aware_queue(self):
        import time

        cmd = server_pool.server_worker_command(
            "/bin/angelo", "/tmp/headless.py", "chan", "/tmp/ws", "/tmp/priv",
            hard_rss_mb=4096,
        )
        self.assertIn("--memory-limit", cmd)
        self.assertEqual(cmd[cmd.index("--memory-limit") + 1], "4096")

        cmd_no_limit = server_pool.server_worker_command(
            "/bin/angelo", "/tmp/headless.py", "chan", "/tmp/ws", "/tmp/priv",
            hard_rss_mb=0,
        )
        self.assertNotIn("--memory-limit", cmd_no_limit)

        active = {"count": 0, "max_concurrent": 0}
        state_lock = threading.Lock()
        first_entered = threading.Event()
        release_first = threading.Event()

        class MemoryTrackingWorker:
            def __init__(self, worker_id, binary, script, workspace_root, allowed_input_roots=(),
                         ready_timeout=10.0, max_jobs=10, max_rss_mb=0, hard_rss_mb=0):
                self.worker_id = worker_id
                self.hard_rss_mb = hard_rss_mb
                self.alive = True
                self.current_rss = 100.0

            def start(self):
                return {"pid": 20000 + self.worker_id, "ops": ["scene_program"]}

            def rss_mb(self):
                return self.current_rss

            def needs_recycle(self):
                return not self.alive

            def call(self, op, payload=None, job_id="", job_dir="", timeout=10.0):
                if payload and payload.get("oom"):
                    raise server_pool.ServerPoolError("Exceeded hard RSS limit", code="MEMORY_LIMIT_EXCEEDED")
                with state_lock:
                    active["count"] += 1
                    active["max_concurrent"] = max(active["max_concurrent"], active["count"])
                try:
                    if payload and payload.get("heavy"):
                        self.current_rss = 900.0
                        first_entered.set()
                        release_first.wait(timeout=5.0)
                    else:
                        time.sleep(0.05)
                    return {"ok": True, "op": op, "result": {"worker": self.worker_id}}
                finally:
                    self.current_rss = 100.0
                    with state_lock:
                        active["count"] -= 1

            def close(self):
                self.alive = False

        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            pool = server_pool.ServerWorkerPool(
                binary=fake_bin, workers=2, workspace_root=Path(td) / "jobs",
                max_total_rss_mb=950.0, hard_worker_rss_mb=4096.0,
                worker_factory=MemoryTrackingWorker,
            )
            pool.start()
            try:
                results = []
                errors = []

                def run_job(payload):
                    try:
                        results.append(pool.submit("scene_program", payload, acquire_timeout=5.0))
                    except Exception as exc:  # noqa: BLE001
                        errors.append(exc)

                t1 = threading.Thread(target=run_job, args=({"heavy": True},))
                t1.start()
                self.assertTrue(first_entered.wait(timeout=2.0))
                # Combined RSS is now 900 + 100 = 1000 MiB >= 950 MiB, so job 2 must queue.
                t2 = threading.Thread(target=run_job, args=({"heavy": False},))
                t2.start()
                time.sleep(0.35)
                self.assertEqual(active["max_concurrent"], 1)
                self.assertGreaterEqual(pool.health()["jobs_queued_for_memory"], 1)
                release_first.set()
                t1.join(timeout=5.0)
                t2.join(timeout=5.0)
                self.assertEqual(errors, [])
                self.assertEqual(len(results), 2)
                self.assertEqual(active["max_concurrent"], 1)

                # Verify MEMORY_LIMIT_EXCEEDED maps to HTTP 507 on the HTTP server.
                httpd = angelo_server.AngeloHTTPServer(("127.0.0.1", 0), pool)
                srv_t = threading.Thread(target=httpd.serve_forever, daemon=True)
                srv_t.start()
                port = httpd.server_address[1]
                try:
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/v1/scene-program",
                        data=json.dumps({"oom": True}).encode("utf-8"),
                        method="POST",
                        headers={"Content-Type": "application/json"},
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req, timeout=3)
                    self.assertEqual(ctx.exception.code, 507)
                    err_body = json.loads(ctx.exception.read())
                    self.assertEqual(err_body["error_code"], "MEMORY_LIMIT_EXCEEDED")
                    self.assertIn("recovery_hint", err_body)

                    # Verify /health exposes memory limits & queue telemetry and OpenAPI documents 507.
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as hresp:
                        hdata = json.loads(hresp.read())
                        self.assertEqual(hdata["max_total_rss_mb"], 950.0)
                        self.assertEqual(hdata["hard_worker_rss_mb"], 4096.0)
                        self.assertGreaterEqual(hdata["jobs_queued_for_memory"], 1)
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/openapi.json", timeout=3) as oresp:
                        odata = json.loads(oresp.read())
                        self.assertIn("507", odata["paths"]["/v1/scene-program"]["post"]["responses"])

                    # Verify async /v1/jobs preserves error_code: MEMORY_LIMIT_EXCEEDED.
                    areq = urllib.request.Request(
                        f"http://127.0.0.1:{port}/v1/jobs",
                        data=json.dumps({"op": "scene_program", "payload": {"oom": True}}).encode("utf-8"),
                        method="POST",
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(areq, timeout=3) as aresp:
                        self.assertEqual(aresp.status, 202)
                        jid = json.loads(aresp.read())["job_id"]
                    snap = {}
                    for _ in range(40):
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/jobs/{jid}", timeout=3) as sresp:
                            snap = json.loads(sresp.read())
                        if snap.get("status") in {"succeeded", "failed"}:
                            break
                        time.sleep(0.05)
                    self.assertEqual(snap.get("status"), "failed")
                    self.assertEqual(snap.get("error_code"), "MEMORY_LIMIT_EXCEEDED")
                finally:
                    httpd.shutdown()
                    httpd.server_close()
            finally:
                pool.close()

    def test_serve_startup_and_atomic_memory_admission_and_monitor_race(self):
        import time
        from unittest.mock import patch

        # 1. serve() constructs pool + HeadlessSessionManager + HTTPServer cleanly across all modes.
        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

            class DummyPool:
                def __init__(self, **kwargs):
                    self.workspace_root = Path(td) / "ws"
                    self.workspace_root.mkdir(parents=True, exist_ok=True)
                    self.kwargs = kwargs

                def start(self):
                    return {"status": "ready"}

                def close(self):
                    pass

            class DummyHTTPD:
                def __init__(self, addr, pool, **kwargs):
                    self.addr = addr
                    self.pool = pool
                    self.kwargs = kwargs

                def serve_forever(self):
                    pass

                def server_close(self):
                    pass

            for mode in ("stateless", "agent", "both"):
                args = angelo_server.parse_args([
                    "--binary", str(fake_bin), "--host", "127.0.0.1", "--port", "0",
                    "--mode", mode, "--hard-worker-rss-mb", "4096", "--max-total-rss-mb", "8192",
                ])
                with patch.object(angelo_server, "ServerWorkerPool", DummyPool), \
                     patch.object(angelo_server, "AngeloHTTPServer", DummyHTTPD):
                    angelo_server.serve(args)

        # 2. Simultaneous acquisition race above max_total_rss_mb admits strictly 1 job at a time.
        active = {"cur": 0, "peak": 0}
        alock = threading.Lock()
        barrier = threading.Barrier(2)

        class AlwaysHeavyWorker:
            def __init__(self, worker_id, binary, script, workspace_root, allowed_input_roots=(),
                         ready_timeout=10.0, max_jobs=10, max_rss_mb=0, hard_rss_mb=0):
                self.worker_id = worker_id
                self.alive = True

            def start(self):
                return {"pid": 30000 + self.worker_id, "ops": ["scene_program"]}

            def rss_mb(self):
                return 600.0  # 2 workers = 1200 MiB > 950 MiB budget even while idle

            def needs_recycle(self):
                return not self.alive

            def call(self, op, payload=None, job_id="", job_dir="", timeout=10.0):
                with alock:
                    active["cur"] += 1
                    active["peak"] = max(active["peak"], active["cur"])
                try:
                    time.sleep(0.25)
                    return {"ok": True, "op": op}
                finally:
                    with alock:
                        active["cur"] -= 1

            def close(self):
                self.alive = False

        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            pool = server_pool.ServerWorkerPool(
                binary=fake_bin, workers=2, workspace_root=Path(td) / "jobs",
                max_total_rss_mb=950.0, worker_factory=AlwaysHeavyWorker,
            )
            pool.start()
            try:
                def run_synced():
                    barrier.wait(timeout=3.0)
                    pool.submit("scene_program", {}, acquire_timeout=5.0)

                t1 = threading.Thread(target=run_synced)
                t2 = threading.Thread(target=run_synced)
                t1.start()
                t2.start()
                t1.join(timeout=5.0)
                t2.join(timeout=5.0)
                self.assertEqual(active["peak"], 1)
            finally:
                pool.close()

        # 3. Slow RSS measurement completing after call() returns must NOT kill the healthy worker.
        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            w = server_pool.WarmServerWorker(1, fake_bin, fake_bin, Path(td), hard_rss_mb=500.0)

            class FakeClient:
                ended = threading.Event()
                closed = False

                def request(self, req, timeout=10.0):
                    time.sleep(0.30)
                    return {"ok": True}

                def close(self):
                    self.closed = True

            class FakeProc:
                pid = 99999

                def poll(self):
                    return None

                def kill(self):
                    pass

            w.client = FakeClient()
            w.process = FakeProc()
            slow_entered = threading.Event()

            def slow_rss():
                slow_entered.set()
                time.sleep(0.45)
                return 900.0  # finishes AFTER call() already returned ok

            w.rss_mb = slow_rss
            ans = w.call("scene_program", {})
            self.assertTrue(ans["ok"])
            time.sleep(0.25)
            self.assertTrue(w.alive)
            self.assertFalse(w.client.closed)


if __name__ == "__main__":
    unittest.main()
