# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests (NO_NUMPY_OK) for cloud-hosted scale-to-zero parking & zero-static-key gateway auth."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = ROOT / "scripts" / "addons_core"
SCRIPTS_ANGELO = ROOT / "scripts" / "angelo"
for _p in (str(ADDONS_CORE), str(SCRIPTS_ANGELO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import angelo_server  # noqa: E402
import angelo_server_mcp  # noqa: E402
from angelo_agent import (  # noqa: E402
    headless_preview_site,
    server_agent,
    server_codex_spec,
    server_gateway_auth,
    server_offload_prefs,
    server_pool_worker,
    server_session_transfer,
)


class _CloudFakeWorker:
    """In-memory deterministic fake Blender worker supporting save/load/preview/tool."""

    started_count = 0

    def __init__(self, worker_id, binary, script, workspace_root, allowed_input_roots=(),
                 ready_timeout=10.0, max_jobs=0, max_rss_mb=0, hard_rss_mb=0,
                 stateful=True, cpu_only=False):
        self.worker_id = worker_id
        self.workspace_root = Path(workspace_root)
        self.cpu_only = bool(cpu_only)
        self.alive = False
        self.ready_info = {"pid": 40000 + worker_id, "render_engines": ["CYCLES"]}
        self.scene_tag = "initial"

    def start(self):
        self.alive = True
        type(self).started_count += 1
        return dict(self.ready_info)

    def rss_mb(self):
        return 128.0 if self.alive else 0.0

    def call(self, op, payload=None, job_id="", job_dir="", timeout=10.0):
        pl = server_pool_worker.stage_inline_inputs(payload or {}, job_dir) if job_dir else dict(payload or {})
        jdir = Path(job_dir) if job_dir else self.workspace_root
        if op == "session_save":
            rel = str(pl.get("output_path") or "scene.blend")
            out_p = jdir / rel
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(f"BLENDER-FAKE:{self.scene_tag}".encode("utf-8"))
            return {"ok": True, "result": {"path": str(out_p), "relative_path": rel}}
        if op == "session_load":
            rel = str(pl.get("input_blend") or "")
            src_p = Path(rel) if Path(rel).is_absolute() else (jdir / rel)
            raw = src_p.read_bytes().decode("utf-8", errors="replace")
            self.scene_tag = raw.split(":", 1)[1] if ":" in raw else raw
            return {"ok": True, "result": {"loaded": self.scene_tag}}
        if op == "session_preview_export":
            glb_p = jdir / "_preview.glb"
            glb_p.write_bytes(b"glTF-FAKE-PREVIEW-" + self.scene_tag.encode("utf-8"))
            return {
                "ok": True,
                "result": {
                    "changed": True,
                    "glb_path": str(glb_p),
                    "bytes": glb_p.stat().st_size,
                    "digest": hashlib.sha256(self.scene_tag.encode("utf-8")).hexdigest()[:16],
                    "report": {"status": "ok", "scene_tag": self.scene_tag},
                },
            }
        if op == "session_state":
            return {"ok": True, "result": {"scene_tag": self.scene_tag, "objects": [self.scene_tag]}}
        if op == "session_tool":
            tool = str(pl.get("tool") or "")
            args = pl.get("arguments") or {}
            if tool == "angelo_scene_program":
                self.scene_tag = str(args.get("tag") or "edited_cube")
            return {"ok": True, "result": {"tool": tool, "scene_tag": self.scene_tag}}
        return {"ok": True, "result": {"op": op}}

    def close(self):
        self.alive = False


class _DummyStatelessPool:
    def __init__(self, ws_root):
        self.workspace_root = Path(ws_root).resolve()
        self.allowed_input_roots = ()
        self.job_timeout = 60.0

    def health(self):
        return {"status": "ready", "workers": 0}

    def close(self):
        pass


class _MockUpstreamGateway:
    """Loopback HTTP server standing in for https://gateway.angelo.studio/v1/codex."""

    def __init__(self):
        self.records = []
        self._lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def do_POST(self):
                clen = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(clen) if clen > 0 else b""
                auth = self.headers.get("Authorization", "")
                gkey = self.headers.get("x-goog-api-key", "")
                with owner._lock:
                    owner.records.append({
                        "path": self.path,
                        "authorization": auth,
                        "x_goog_api_key": gkey,
                        "body": body.decode("utf-8", errors="replace"),
                    })
                if "trigger-secret-echo" in body.decode("utf-8", errors="replace"):
                    err_payload = json.dumps({"error": f"Upstream rejected {auth}"}).encode("utf-8")
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err_payload)))
                    self.end_headers()
                    self.wfile.write(err_payload)
                    return
                resp = json.dumps({
                    "ok": True,
                    "path": self.path,
                    "seen_auth_prefix": auth[:12],
                    "token_digest": hashlib.sha256((auth or gkey).encode("utf-8")).hexdigest()[:12],
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1/codex"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _write_gateway_standin_codex(path):
    """Create a tiny Python stand-in for `codex app-server` that calls `LocalGatewayAuthProxy`."""
    script = '''#!/usr/bin/env python3
import json, os, sys, urllib.error, urllib.request

proxy_url = os.environ.get("ANGELO_GATEWAY_PROXY_URL", "")
proxy_key = os.environ.get("ANGELO_AGENT_API_KEY", "")
threads = {}
seq = 0

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\\n")
    sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}
    if method == "initialize":
        send({"id": mid, "result": {"serverInfo": {"name": "standin-gateway-codex"}}})
    elif method == "thread/start":
        seq += 1
        tid = f"thr_{seq}"
        mp = str(params.get("modelProvider") or "gateway_slot_0")
        slot = mp.rsplit("_", 1)[-1] if mp.startswith("gateway_slot_") else "0"
        threads[tid] = slot
        send({"id": mid, "result": {"thread": {"id": tid}}})
    elif method == "turn/start":
        tid = str(params.get("threadId") or "")
        slot = threads.get(tid, "0")
        prompt = ""
        for item in (params.get("input") or []):
            if isinstance(item, dict) and item.get("text"):
                prompt = str(item["text"])
        turn_id = f"turn_{seq}"
        send({"id": mid, "result": {"turn": {"id": turn_id}}})
        if "echo-secret-error" in prompt:
            # Simulate a failure where upstream echoes the Authorization token.
            req = urllib.request.Request(
                f"{proxy_url}/slot/{slot}/responses",
                data=json.dumps({"prompt": "trigger-secret-echo"}).encode("utf-8"),
                headers={"Authorization": f"Bearer {proxy_key}", "Content-Type": "application/json"},
                method="POST",
            )
            try:
                urllib.request.urlopen(req, timeout=5)
            except urllib.error.HTTPError as exc:
                err_txt = exc.read().decode("utf-8", errors="replace")
                send({"method": "turn/completed", "params": {
                    "threadId": tid, "turnId": turn_id,
                    "turn": {"id": turn_id, "status": "failed", "error": {"message": err_txt}},
                }})
                continue
        req = urllib.request.Request(
            f"{proxy_url}/slot/{slot}/responses",
            data=json.dumps({"prompt": prompt, "env_has_real_key": "tok_turn_" in json.dumps(dict(os.environ))}).encode("utf-8"),
            headers={"Authorization": f"Bearer {proxy_key}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            gw_data = json.loads(resp.read().decode("utf-8"))
        reply = json.dumps({"gw": gw_data, "slot": slot, "env_leaked": "tok_turn_" in json.dumps(dict(os.environ))})
        send({"method": "item/completed", "params": {
            "threadId": tid, "turnId": turn_id,
            "item": {"type": "agentMessage", "text": reply},
        }})
        send({"method": "turn/completed", "params": {
            "threadId": tid, "turnId": turn_id,
            "turn": {"id": turn_id, "status": "completed"},
        }})
    elif mid is not None:
        send({"id": mid, "result": {}})
'''
    p = Path(path)
    p.write_text(script, encoding="utf-8")
    os.chmod(p, 0o755)
    return str(p)


class CloudColdRehydrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="angelo_cloud_rehydrate_"))
        _CloudFakeWorker.started_count = 0

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_park_on_shutdown_and_cold_rehydration_preserves_id_preview_and_scene(self):
        # Container #1: create stateful session with preview, edit scene, then shut down gracefully.
        mgr1 = server_agent.HeadlessSessionManager(
            binary="/fake/Angelo",
            workspace_root=self.tmp,
            session_idle_seconds=0.0,
            worker_factory=_CloudFakeWorker,
            allow_agent=False,
            park_on_idle=True,
            park_on_shutdown=True,
        )
        sess1 = mgr1.create(agent=False, preview=True)
        sid = sess1.session_id
        orig_token = sess1.preview.token
        orig_url = sess1.preview_url()
        sess1.run_tool("angelo_scene_program", {"tag": "cyberpunk_alley_v2"})
        self.assertEqual(_CloudFakeWorker.started_count, 1)

        # Graceful shutdown (SIGTERM scale-to-zero) auto-parks active session and keeps _parked/<sid>.
        mgr1.close_all()
        pdir = self.tmp / "_parked" / sid
        self.assertTrue((pdir / "manifest.json").is_file())
        self.assertTrue((pdir / "checkpoint.blend").is_file())
        self.assertTrue((pdir / "preview.glb").is_file())
        self.assertTrue((pdir / "preview_report.json").is_file())

        # Container #2: cold boot on same persistent workspace volume.
        starts_before_boot = _CloudFakeWorker.started_count
        mgr2 = server_agent.HeadlessSessionManager(
            binary="/fake/Angelo",
            workspace_root=self.tmp,
            session_idle_seconds=0.0,
            worker_factory=_CloudFakeWorker,
            allow_agent=False,
            park_on_idle=True,
            park_on_shutdown=True,
        )
        try:
            # Boot MUST rehydrate in zero-RAM parked state without launching Blender!
            self.assertEqual(_CloudFakeWorker.started_count, starts_before_boot)
            h = mgr2.health()
            self.assertEqual(h["active_sessions"], 0)
            self.assertEqual(h["parked_sessions"], 1)
            self.assertEqual(h["rehydrated_sessions"], 1)
            self.assertTrue(h["park_on_shutdown"])

            rehydrated = mgr2.get(sid)
            self.assertIsNotNone(rehydrated)
            st = rehydrated.status()
            self.assertEqual(st["state"], "parked")
            self.assertEqual(st["preview_token"], orig_token)
            self.assertEqual(st["preview_url"], orig_url)
            prev = mgr2.get_preview(orig_token)
            self.assertIsNotNone(prev)
            # Persisted preview snapshot is orbitable immediately while parked (0 MB Blender RAM).
            self.assertGreaterEqual(prev.version, 1)
            snap_glb, snap_rep = prev.snapshot_bytes()
            self.assertTrue(snap_glb.startswith(b"glTF-FAKE-PREVIEW-"))
            rep = json.loads(snap_rep.decode("utf-8"))
            self.assertEqual(rep.get("status"), "parked")
            self.assertEqual((rep.get("capabilities") or {}).get("compare"), False)
            # Inspecting while parked must NOT wake the worker.
            self.assertIsNone(rehydrated.scene_state_if_awake())
            self.assertEqual(_CloudFakeWorker.started_count, starts_before_boot)

            # Waking verifies SHA-256, boots worker #2, restores scene state, and RETAINS checkpoint for crash recovery.
            woke = mgr2.wake_session(sid)
            self.assertEqual(woke["state"], "running")
            self.assertEqual(_CloudFakeWorker.started_count, starts_before_boot + 1)
            self.assertEqual(rehydrated.scene_state()["scene_tag"], "cyberpunk_alley_v2")
            self.assertGreaterEqual(rehydrated.preview.version, 1)
            self.assertTrue(pdir.exists(), "Checkpoint must be retained after wake until explicit delete or TTL")

            # Explicit delete clears workspace & parked state permanently.
            self.assertTrue(mgr2.close_session(sid, remove_workspace=True))
            self.assertIsNone(mgr2.get(sid))
            self.assertFalse(pdir.exists())
        finally:
            mgr2.close_all()

    def test_lazy_rehydration_ttl_symlink_rejection_and_http_tamper_and_capacity(self):
        # Seed a valid parked checkpoint, an expired checkpoint, and a symlink escape under _parked/.
        park_root = self.tmp / "_parked"
        park_root.mkdir(parents=True, exist_ok=True)
        outside = self.tmp / "outside_secret.blend"
        outside.write_bytes(b"SECRET_OUTSIDE")

        # 1. Symlink escape directory must be ignored on boot and refused on lookup.
        sym_dir = park_root / "symlink_sess"
        target_dir = self.tmp / "ext_dir"
        target_dir.mkdir()
        os.symlink(target_dir, sym_dir)

        # 2. Expired checkpoint (past TTL=10s) must be collected on startup, never resurrected.
        exp_dir = park_root / "expired_sess"
        exp_dir.mkdir()
        exp_data = b"BLENDER-FAKE:old"
        (exp_dir / "checkpoint.blend").write_bytes(exp_data)
        (exp_dir / "manifest.json").write_text(json.dumps({
            "format": "angelo.parked-session/1",
            "session_id": "expired_sess",
            "sha256": hashlib.sha256(exp_data).hexdigest(),
            "bytes": len(exp_data),
            "parked_at": time.time() - 600.0,
        }), encoding="utf-8")

        mgr = server_agent.HeadlessSessionManager(
            binary="/fake/Angelo",
            workspace_root=self.tmp,
            max_sessions=1,
            session_idle_seconds=0.0,
            worker_factory=_CloudFakeWorker,
            allow_agent=False,
            park_on_idle=True,
            parked_ttl_seconds=10.0,
        )
        httpd = angelo_server.AngeloHTTPServer(
            ("127.0.0.1", 0), _DummyStatelessPool(self.tmp), mode="both", sessions=mgr,
        )
        srv_t = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_t.start()
        port = httpd.server_address[1]
        try:
            self.assertIsNone(mgr.get("symlink_sess"))
            self.assertIsNone(mgr.get("../escape"))
            self.assertIsNone(mgr.get("expired_sess"))
            self.assertFalse(exp_dir.exists())

            # 3. Lazy checkpoint appearing on shared NAS after boot is discovered on demand.
            lazy_dir = park_root / "lazy_sess_1"
            lazy_dir.mkdir()
            lazy_data = b"BLENDER-FAKE:from_nas"
            (lazy_dir / "checkpoint.blend").write_bytes(lazy_data)
            (lazy_dir / "manifest.json").write_text(json.dumps({
                "format": "angelo.parked-session/1",
                "session_id": "lazy_sess_1",
                "sha256": hashlib.sha256(lazy_data).hexdigest(),
                "bytes": len(lazy_data),
                "parked_at": time.time(),
                "enable_preview": False,
            }), encoding="utf-8")
            lazy = mgr.get("lazy_sess_1")
            self.assertIsNotNone(lazy)
            self.assertEqual(lazy.status()["state"], "parked")

            # 4. Occupying max_sessions=1 causes HTTP /wake on parked session to return 429 LIMIT_EXCEEDED.
            active = mgr.create(agent=False, preview=False)
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/sessions/lazy_sess_1/wake",
                data=b"{}", method="POST", headers={"Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 429)
            self.assertEqual(json.loads(ctx.exception.read())["error_code"], "LIMIT_EXCEEDED")
            mgr.close_session(active.session_id)

            # 5. Tampering checkpoint bytes returns HTTP 409 CHECKPOINT_INVALID on /wake.
            with open(lazy_dir / "checkpoint.blend", "ab") as fh:
                fh.write(b"TAMPER")
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx2.exception.code, 409)
            self.assertEqual(json.loads(ctx2.exception.read())["error_code"], "CHECKPOINT_INVALID")
        finally:
            httpd.shutdown()
            httpd.server_close()
            mgr.close_all()

    def test_audit_p0_lock_isolation_park_durability_auto_wake_and_http_routes(self):
        started_ev = threading.Event()
        release_ev = threading.Event()
        fail_save = {"on": False}

        class _SlowAndFailWorker(_CloudFakeWorker):
            def call(self, op, payload=None, job_id="", job_dir="", timeout=10.0):
                if op == "session_tool" and (payload or {}).get("tool") == "slow_op":
                    started_ev.set()
                    release_ev.wait(timeout=5.0)
                    return {"ok": True, "result": {"slow": True}}
                if op == "session_save" and fail_save["on"]:
                    raise RuntimeError("simulated disk full during park")
                return super().call(op, payload=payload, job_id=job_id, job_dir=job_dir, timeout=timeout)

        # 1. Slow worker op must NEVER block status(), active_ops, or manager get()/reap_idle().
        mgr = server_agent.HeadlessSessionManager(
            binary="/fake/Angelo",
            workspace_root=self.tmp,
            persist_root=self.tmp / "persist_vol",
            max_sessions=1,
            session_idle_seconds=1.0,
            worker_factory=_SlowAndFailWorker,
            allow_agent=False,
            park_on_idle=True,
            park_on_shutdown=True,
            preview_frame_ancestors="https://console.angelo.studio",
        )
        httpd = angelo_server.AngeloHTTPServer(
            ("127.0.0.1", 0), _DummyStatelessPool(self.tmp), mode="both", sessions=mgr,
        )
        srv_t = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_t.start()
        port = httpd.server_address[1]
        try:
            sess = mgr.create(agent=False, preview=True)
            t = threading.Thread(target=sess.run_tool, args=("slow_op", {}))
            t.start()
            self.assertTrue(started_ev.wait(timeout=3.0))
            t0 = time.monotonic()
            st = sess.status()
            self.assertEqual(sess.active_ops, 1)
            self.assertIs(mgr.get(sess.session_id), sess)
            self.assertEqual(mgr.reap_idle(), 0)
            self.assertLess(time.monotonic() - t0, 0.5, "status()/reap_idle() blocked on slow worker lock!")
            self.assertEqual(st["active_ops"], 1)
            release_ev.set()
            t.join(timeout=3.0)

            # 2. Failed idle park MUST NOT delete the live session.
            fail_save["on"] = True
            sess.last_used = time.monotonic() - 600.0
            self.assertEqual(mgr.reap_idle(), 0)
            self.assertFalse(sess.parked)
            self.assertNotEqual(sess.status()["state"], "closed")
            self.assertIs(mgr.get(sess.session_id), sess)
            self.assertIn("disk full", sess.last_park_error)
            fail_save["on"] = False

            # 3. Preview iframe CSP opt-in & validation.
            self.assertEqual(
                headless_preview_site.validate_frame_ancestors("https://console.angelo.studio"),
                ("https://console.angelo.studio",),
            )
            with self.assertRaises(ValueError):
                headless_preview_site.validate_frame_ancestors("http://console.angelo.studio")
            with self.assertRaises(ValueError):
                headless_preview_site.validate_frame_ancestors("*")
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{sess.preview_url()}", timeout=5) as resp:
                csp = resp.headers.get("Content-Security-Policy", "")
                self.assertIn("frame-ancestors 'self' https://console.angelo.studio", csp)
                self.assertEqual(resp.headers.get("Cross-Origin-Resource-Policy"), "cross-origin")

            # 4. HEAD /healthz and GET /pre-stop lifecycle hook + SSE park close.
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("HEAD", "/healthz")
            hresp = conn.getresponse()
            hresp.read()
            self.assertEqual(hresp.status, 200)
            conn.close()

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/pre-stop", timeout=5) as pre:
                pre_data = json.loads(pre.read())
                self.assertTrue(pre_data["ok"])
                self.assertEqual(pre_data["parked"], 1)
            self.assertTrue(sess.parked)
            self.assertTrue((self.tmp / "persist_vol" / "_parked" / sess.session_id / "manifest.json").is_file())

            # Preview SSE on parked session emits event: parked and closes immediately (never hangs scale-to-zero).
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/v1/preview/{sess.preview.token}/events", timeout=3
            ) as sse:
                sse_body = sse.read().decode("utf-8")
                self.assertIn("event: parked", sse_body)

            # 5. Implicit auto-wake via /tool when max_sessions=1 is full returns 429 LIMIT_EXCEEDED + Retry-After.
            sess_b = mgr.create(agent=False, preview=False)
            tool_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/sessions/{sess.session_id}/tool",
                data=json.dumps({"tool": "angelo_scene_program", "arguments": {"tag": "blocked"}}).encode("utf-8"),
                method="POST", headers={"Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_cap:
                urllib.request.urlopen(tool_req, timeout=5)
            self.assertEqual(ctx_cap.exception.code, 429)
            self.assertEqual(json.loads(ctx_cap.exception.read())["error_code"], "LIMIT_EXCEEDED")
            self.assertTrue(ctx_cap.exception.headers.get("Retry-After"))
            mgr.close_session(sess_b.session_id)

            # 6. Transfer-Encoding: chunked rejected cleanly with 411 Length Required.
            conn2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn2.putrequest("POST", "/v1/sessions")
            conn2.putheader("Content-Type", "application/json")
            conn2.putheader("Transfer-Encoding", "chunked")
            conn2.endheaders()
            conn2.send(b"2\r\n{}\r\n0\r\n\r\n")
            c_resp = conn2.getresponse()
            c_resp.read()
            self.assertEqual(c_resp.status, 411)
            conn2.close()

            # 7. GET /v1/sessions/{id}?include_history=1 exposes persisted history.
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/v1/sessions/{sess.session_id}?include_history=1", timeout=5
            ) as s_resp:
                s_data = json.loads(s_resp.read())
                self.assertIn("history", s_data)

            # 8. OpenAPI documents securitySchemes & /pre-stop.
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/openapi.json", timeout=5) as oa:
                schema = json.loads(oa.read())
                self.assertIn("bearerAuth", (schema.get("components") or {}).get("securitySchemes") or {})
                self.assertIn("/pre-stop", schema.get("paths") or {})
        finally:
            httpd.shutdown()
            httpd.server_close()
            mgr.close_all()


class CloudGatewayAuthProxyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="angelo_cloud_gw_"))
        self.upstream = _MockUpstreamGateway()

    def tearDown(self):
        self.upstream.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_url_validation_slot_isolation_and_zero_persistence(self):
        # Reject insecure non-loopback HTTP, embedded credentials, and query params.
        for bad in (
            "",
            "http://gateway.angelo.studio/v1/codex",
            "https://user:pass@gateway.angelo.studio/v1",
            "https://gateway.angelo.studio/v1?foo=bar",
            "ftp://gateway.angelo.studio/v1",
        ):
            with self.assertRaises(ValueError):
                server_gateway_auth.validate_upstream_base_url(bad)
        ok_https = server_gateway_auth.validate_upstream_base_url("https://gateway.angelo.studio/v1/codex/")
        self.assertEqual(ok_https["host"], "gateway.angelo.studio")
        self.assertEqual(ok_https["base_path"], "/v1/codex")

        proxy = server_gateway_auth.LocalGatewayAuthProxy(self.upstream.base_url, slots=2)
        try:
            port = proxy.ensure_started()
            # Wrong loopback secret -> 401.
            bad_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/slot/0/responses",
                data=b"{}", method="POST",
                headers={"Authorization": "Bearer wrong-secret", "Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_req, timeout=5)
            self.assertEqual(ctx.exception.code, 401)

            # Idle slot with valid loopback secret -> 401 (no active turn token).
            idle_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/slot/0/responses",
                data=b"{}", method="POST",
                headers={"Authorization": f"Bearer {proxy.proxy_secret}", "Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                urllib.request.urlopen(idle_req, timeout=5)
            self.assertEqual(ctx2.exception.code, 401)

            # Concurrent two-tenant turns stay strictly isolated across slots 0 and 1.
            s0, mp0 = proxy.acquire_turn_slot("sessA", "tok_alice_111")
            s1, mp1 = proxy.acquire_turn_slot("sessB", "tok_bob_222")
            self.assertNotEqual(s0, s1)
            self.assertEqual(mp0, f"gateway_slot_{s0}")
            self.assertEqual(mp1, f"gateway_slot_{s1}")

            # Path traversal rejected -> 400.
            trav_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/slot/{s0}/..%2fadmin",
                data=b"{}", method="POST",
                headers={"Authorization": f"Bearer {proxy.proxy_secret}", "Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx3:
                urllib.request.urlopen(trav_req, timeout=5)
            self.assertEqual(ctx3.exception.code, 400)

            for slot_idx, expected_tok in ((s0, "tok_alice_111"), (s1, "tok_bob_222")):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/slot/{slot_idx}/responses",
                    data=b'{"input":"hi"}', method="POST",
                    headers={"Authorization": f"Bearer {proxy.proxy_secret}", "Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = json.loads(resp.read())
                    expected_digest = hashlib.sha256(f"Bearer {expected_tok}".encode("utf-8")).hexdigest()[:12]
                    self.assertEqual(body["token_digest"], expected_digest)
                    self.assertEqual(body["path"], "/v1/codex/responses")

            # After release, token is immediately wiped from RAM.
            proxy.release_turn_slot(s0)
            self.assertEqual(proxy.token_for_slot(s0), "")
            with self.assertRaises(urllib.error.HTTPError) as ctx4:
                urllib.request.urlopen(idle_req, timeout=5)
            self.assertEqual(ctx4.exception.code, 401)
            proxy.release_turn_slot(s1)

            # Slot exhaustion raises GatewaySlotsBusyError (never steals active slots) and quarantine isolates slots.
            qa, _ = proxy.acquire_turn_slot("sess1", "tok_1")
            qb, _ = proxy.acquire_turn_slot("sess2", "tok_2")
            with self.assertRaises(server_gateway_auth.GatewaySlotsBusyError):
                proxy.acquire_turn_slot("sess3", "tok_3")
            proxy.quarantine_slot(qa)
            proxy.release_turn_slot(qb)
            qc, _ = proxy.acquire_turn_slot("sess3", "tok_3")
            self.assertEqual(qc, qb, "Quarantined slot must not be reassigned until clear_quarantine()")
            with self.assertRaises(server_gateway_auth.GatewaySlotsBusyError):
                proxy.acquire_turn_slot("sess4", "tok_4")
            proxy.clear_quarantine()
            proxy.release_turn_slot(qc)

            # Transfer-Encoding: chunked rejected with 411 on loopback proxy too (with active slot).
            q_chunk, _ = proxy.acquire_turn_slot("sess_chunk", "tok_chunk")
            conn_gw = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn_gw.putrequest("POST", f"/slot/{q_chunk}/responses")
            conn_gw.putheader("Authorization", f"Bearer {proxy.proxy_secret}")
            conn_gw.putheader("Transfer-Encoding", "chunked")
            conn_gw.endheaders()
            conn_gw.send(b"2\r\n{}\r\n0\r\n\r\n")
            gw_resp = conn_gw.getresponse()
            gw_resp.read()
            self.assertEqual(gw_resp.status, 411)
            conn_gw.close()
            proxy.release_turn_slot(q_chunk)

            # Verify Codex launch spec wires all slots with proxy_secret and requires zero static keys.
            fake_codex = self.tmp / "fake_codex"
            fake_codex.write_text("#!/bin/sh\n", encoding="utf-8")
            launch = server_codex_spec.build_codex_app_server_launch(
                str(fake_codex), provider="auto", environ={}, codex_home=self.tmp / "codex_home",
                gateway_proxy=proxy,
            )
            self.assertEqual(launch["provider"], "gateway")
            self.assertEqual(launch["env"]["ANGELO_AGENT_API_KEY"], proxy.proxy_secret)
            self.assertIn("127.0.0.1", launch["env"]["NO_PROXY"])
            cmd_str = " ".join(launch["cmd"])
            self.assertIn("model_providers.gateway_slot_0.base_url=", cmd_str)
            self.assertIn("model_providers.gateway_slot_1.base_url=", cmd_str)
        finally:
            proxy.close()

    def test_end_to_end_http_chat_with_per_request_token_and_redaction(self):
        standin = _write_gateway_standin_codex(self.tmp / "standin_codex.py")
        codex_rt = server_agent.SharedCodexRuntime(
            command_override=[sys.executable, standin],
            base_url=self.upstream.base_url,
            allow_request_token=True,
            gateway_slots=2,
            idle_seconds=60.0,
            environ={"PATH": os.environ.get("PATH", "")},
        )
        mgr = server_agent.HeadlessSessionManager(
            binary="/fake/Angelo",
            workspace_root=self.tmp,
            session_idle_seconds=0.0,
            codex_runtime=codex_rt,
            worker_factory=_CloudFakeWorker,
            allow_agent=True,
        )
        httpd = angelo_server.AngeloHTTPServer(
            ("127.0.0.1", 0), _DummyStatelessPool(self.tmp),
            mode="both", sessions=mgr, allow_request_agent_token=True,
        )
        srv_t = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_t.start()
        port = httpd.server_address[1]
        try:
            sess = mgr.create(agent=True, preview=False)
            chat_url = f"http://127.0.0.1:{port}/v1/sessions/{sess.session_id}/chat"

            # 1. Missing X-Angelo-Agent-Token fails closed with 401 AGENT_AUTH_REQUIRED.
            req_no_tok = urllib.request.Request(
                chat_url, data=json.dumps({"prompt": "build a table"}).encode("utf-8"),
                method="POST", headers={"Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx1:
                urllib.request.urlopen(req_no_tok, timeout=5)
            self.assertEqual(ctx1.exception.code, 401)
            self.assertEqual(json.loads(ctx1.exception.read())["error_code"], "AGENT_AUTH_REQUIRED")

            # 2. Invalid token with whitespace -> 400 BAD_REQUEST.
            req_bad_tok = urllib.request.Request(
                chat_url, data=json.dumps({"prompt": "build a table"}).encode("utf-8"),
                method="POST", headers={
                    "Content-Type": "application/json",
                    "X-Angelo-Agent-Token": "tok with space",
                },
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                urllib.request.urlopen(req_bad_tok, timeout=5)
            self.assertEqual(ctx2.exception.code, 400)

            # 3. Valid ephemeral per-turn token forwards to upstream gateway and never leaks into Codex env.
            ephemeral_tok = "tok_turn_secret_987654321"
            req_ok = urllib.request.Request(
                chat_url, data=json.dumps({"prompt": "build a table"}).encode("utf-8"),
                method="POST", headers={
                    "Content-Type": "application/json",
                    "X-Angelo-Agent-Token": ephemeral_tok,
                },
            )
            with urllib.request.urlopen(req_ok, timeout=10) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read())
                self.assertTrue(data["ok"])
                parsed_reply = json.loads(data["reply"])
                self.assertFalse(parsed_reply["env_leaked"])
                expected_dig = hashlib.sha256(f"Bearer {ephemeral_tok}".encode("utf-8")).hexdigest()[:12]
                self.assertEqual(parsed_reply["gw"]["token_digest"], expected_dig)

            # Upstream received the exact ephemeral bearer token and NEVER the local proxy secret.
            self.assertEqual(self.upstream.records[-1]["authorization"], f"Bearer {ephemeral_tok}")

            # 4. Upstream/Codex error echoing the token MUST be redacted in HTTP response.
            secret_err_tok = "tok_turn_must_redact_42"
            req_err = urllib.request.Request(
                chat_url, data=json.dumps({"prompt": "echo-secret-error"}).encode("utf-8"),
                method="POST", headers={
                    "Content-Type": "application/json",
                    "X-Angelo-Agent-Token": secret_err_tok,
                },
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx3:
                urllib.request.urlopen(req_err, timeout=10)
            self.assertEqual(ctx3.exception.code, 500)
            err_raw = ctx3.exception.read().decode("utf-8")
            self.assertNotIn(secret_err_tok, err_raw)
            self.assertIn("[REDACTED]", err_raw)
        finally:
            httpd.shutdown()
            httpd.server_close()
            mgr.close_all()

        # 5. Server with allow_request_agent_token=False MUST fail closed (403 REQUEST_TOKEN_DISABLED).
        codex_rt2 = server_agent.SharedCodexRuntime(
            command_override=[sys.executable, standin], idle_seconds=60.0,
        )
        mgr2 = server_agent.HeadlessSessionManager(
            binary="/fake/Angelo", workspace_root=self.tmp, session_idle_seconds=0.0,
            codex_runtime=codex_rt2, worker_factory=_CloudFakeWorker, allow_agent=True,
        )
        httpd2 = angelo_server.AngeloHTTPServer(
            ("127.0.0.1", 0), _DummyStatelessPool(self.tmp),
            mode="both", sessions=mgr2, allow_request_agent_token=False,
        )
        t2 = threading.Thread(target=httpd2.serve_forever, daemon=True)
        t2.start()
        try:
            sess2 = mgr2.create(agent=True, preview=False)
            req_forbid = urllib.request.Request(
                f"http://127.0.0.1:{httpd2.server_address[1]}/v1/sessions/{sess2.session_id}/chat",
                data=json.dumps({"prompt": "hello"}).encode("utf-8"),
                method="POST", headers={
                    "Content-Type": "application/json",
                    "X-Angelo-Agent-Token": "tok_should_be_refused",
                },
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx4:
                urllib.request.urlopen(req_forbid, timeout=5)
            self.assertEqual(ctx4.exception.code, 403)
            self.assertEqual(json.loads(ctx4.exception.read())["error_code"], "REQUEST_TOKEN_DISABLED")
        finally:
            httpd2.shutdown()
            httpd2.server_close()
            mgr2.close_all()


class McpBridgeAndDesktopOffloadAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="angelo_mcp_desktop_"))
        _CloudFakeWorker.started_count = 0

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_mcp_bridge_v321_tools_cas_upload_download_ping_and_https_guard(self):
        mgr = server_agent.HeadlessSessionManager(
            binary="/fake/Angelo",
            workspace_root=self.tmp,
            session_idle_seconds=0.0,
            worker_factory=_CloudFakeWorker,
            allow_agent=False,
            park_on_idle=True,
            park_on_shutdown=True,
        )
        auth_tok = "mcp_test_secret_token_99"
        httpd = angelo_server.AngeloHTTPServer(
            ("127.0.0.1", 0), _DummyStatelessPool(self.tmp),
            mode="both", sessions=mgr, auth_token=auth_tok,
        )
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        try:
            # 1. ping & tools/list expose all 17 tools.
            self.assertEqual(
                angelo_server_mcp.dispatch_rpc({"jsonrpc": "2.0", "id": 1, "method": "ping"}, base),
                {"jsonrpc": "2.0", "id": 1, "result": {}},
            )
            listed = angelo_server_mcp.dispatch_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, base)
            tool_names = {item["name"] for item in listed["result"]["tools"]}
            self.assertEqual(len(tool_names), 17)
            for expected in (
                "angelo_server_health", "angelo_server_upload", "angelo_server_download",
                "angelo_server_job_cancel", "angelo_server_session_manage",
            ):
                self.assertIn(expected, tool_names)

            # 2. Non-loopback http:// rejected by default.
            bad_http = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "angelo_server_health", "arguments": {}}},
                "http://remote.example.com:8420", token=auth_tok,
            )
            self.assertTrue(bad_http["result"]["isError"])
            self.assertIn("https://", bad_http["result"]["content"][0]["text"])

            # 3. CAS upload -> create session with upload_id -> park -> wake -> download saved blend.
            src_blend = self.tmp / "local_input.blend"
            src_blend.write_bytes(b"BLENDER-FAKE:from_cas_upload")
            up = angelo_server_mcp.handle_tool_call(
                "angelo_server_upload", {"file_path": str(src_blend)}, base, token=auth_tok,
            )
            self.assertTrue(up["ok"], up)
            upload_id = up["upload_id"]

            created = angelo_server_mcp.handle_tool_call(
                "angelo_server_session_create",
                {"agent": False, "preview": True, "upload_id": upload_id},
                base, token=auth_tok,
            )
            self.assertTrue(created["ok"], created)
            sid = created["session"]["session_id"]
            self.assertTrue(str(created["session"]["preview_url"]).startswith(base))
            self.assertEqual(mgr.get(sid).scene_state()["scene_tag"], "from_cas_upload")

            parked = angelo_server_mcp.handle_tool_call(
                "angelo_server_session_manage", {"action": "park", "session_id": sid}, base, token=auth_tok,
            )
            self.assertTrue(parked["ok"], parked)
            self.assertEqual((parked.get("session") or parked).get("state"), "parked")

            woke = angelo_server_mcp.handle_tool_call(
                "angelo_server_session_manage", {"action": "wake", "session_id": sid}, base, token=auth_tok,
            )
            self.assertTrue(woke["ok"], woke)
            self.assertEqual((woke.get("session") or woke).get("state"), "running")

            saved = angelo_server_mcp.handle_tool_call(
                "angelo_server_session_manage",
                {"action": "save", "session_id": sid, "output_path": "saved_out.blend"},
                base, token=auth_tok,
            )
            self.assertTrue(saved["ok"], saved)
            dl_url = saved.get("download_url") or (saved.get("result") or {}).get("download_url") or f"/v1/sessions/{sid}/files/saved_out.blend"
            dl_target = self.tmp / "downloaded_out.blend"
            dl = angelo_server_mcp.handle_tool_call(
                "angelo_server_download",
                {"download_url": dl_url, "output_path": str(dl_target)},
                base, token=auth_tok,
            )
            self.assertTrue(dl["ok"], dl)
            self.assertEqual(dl_target.read_bytes(), b"BLENDER-FAKE:from_cas_upload")

            # 4. Native MCP image extraction from png_b64 payloads.
            cleaned, imgs = angelo_server_mcp._extract_images({"ok": True, "png_b64": "AAAA", "nested": {"images_b64": ["BBBB"]}})
            self.assertEqual(imgs, ["AAAA", "BBBB"])
            self.assertNotIn("png_b64", cleaned)

            # 5. Desktop probe_server fails closed on 401 from /capabilities and succeeds with valid token.
            bad_probe = server_offload_prefs.probe_server(url=base, token="wrong-token")
            self.assertFalse(bad_probe["ok"])
            self.assertFalse(bad_probe.get("auth_ok"))
            ok_probe = server_offload_prefs.probe_server(url=base, token=auth_tok)
            self.assertTrue(ok_probe["ok"])
            self.assertTrue(ok_probe.get("auth_ok"))
        finally:
            httpd.shutdown()
            httpd.server_close()
            mgr.close_all()

    def test_desktop_offload_prefs_uses_real_key_store_open_store_api(self):
        mem = {}

        class _FakeKeyBackend:
            service = ""
            comment = ""

            def probe(self):
                return True

            def write(self, account, secret, label, interactive=False):
                mem[(self.service, account)] = secret
                return True

            def read(self, account, interactive=False):
                return mem.get((self.service, account))

            def delete(self, account, interactive=False):
                mem.pop((self.service, account), None)
                return True

        orig_open = server_offload_prefs.key_store.open_store
        orig_env = os.environ.pop("ANGELO_SERVER_AUTH_TOKEN", None)
        try:
            server_offload_prefs.key_store.open_store = lambda background=False: (_FakeKeyBackend(), "ok")
            self.assertTrue(server_offload_prefs.save_token("desktop_secret_token_42"))
            self.assertEqual(server_offload_prefs.load_token(), "desktop_secret_token_42")
            server_offload_prefs.delete_token()
            self.assertEqual(server_offload_prefs.load_token(), "")
        finally:
            server_offload_prefs.key_store.open_store = orig_open
            if orig_env is not None:
                os.environ["ANGELO_SERVER_AUTH_TOKEN"] = orig_env


if __name__ == "__main__":
    unittest.main()
