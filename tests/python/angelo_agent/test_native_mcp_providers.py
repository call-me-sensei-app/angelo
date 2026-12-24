# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for native Provider MCP support (OAuth 2.1 PKCE, Streamable HTTP MCP client, Media Studio)."""

import suite_isolation  # noqa: F401

import base64
import hashlib
import http.client
import io
import json
import socket
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from angelo_agent import (
    api_connections,
    connection_access,
    connection_form,
    connections,
    generative,
    managed_policy,
    mcp_client,
    mcp_media,
    mcp_media_args,
    mcp_oauth,
    mcp_sessions,
    mcp_store,
    provider_registry,
    providers_page_model,
    studio_service_routes,
    studio_state,
)
from angelo_agent.provider_registry import (
    CODING,
    GENAI,
    HTTP_MODES,
    MCP_MODES,
    SPECS,
    TEAM_MODES,
    billing_label,
    is_mcp,
    is_native_signin,
    mcp_mode,
    methods,
    service_mode,
    team_mode,
    uses_key,
)


def _tiny_png():
    import zlib
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    raw = b"\x00" + b"\xff\x00\x00\x00\xff\x00" + b"\x00" + b"\x00\x00\xff\xff\xff\xff"
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _tiny_glb():
    doc = json.dumps({"asset": {"version": "2.0"}, "scenes": [{"nodes": []}], "scene": 0}).encode("utf-8")
    pad = (4 - (len(doc) % 4)) % 4
    doc += b" " * pad
    total = 12 + 8 + len(doc)
    return b"glTF" + struct.pack("<III", 2, total, len(doc)) + b"JSON" + doc


def _tiny_mp4():
    return b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"


class FakeTokens:
    def __init__(self, initial="tok_initial_secret", refreshed="tok_refreshed_secret"):
        self.current = initial
        self.refreshed = refreshed
        self.refresh_calls = 0

    def access_token(self, stale="", owner=None):
        if stale and stale == self.current:
            self.refresh_calls += 1
            self.current = self.refreshed
        return self.current

    def redact(self, text):
        return str(text).replace(self.current, "[REDACTED]").replace(self.refreshed, "[REDACTED]")

    def scope_digest(self):
        return "fake-mcp-scope-digest"


class McpRegistryTests(unittest.TestCase):
    EXPECTED = {
        "tripo_mcp": "tripo_api",
        "meshy_mcp": "meshy_api",
        "magnific_mcp": "magnific_api",
        "higgsfield_mcp": "higgsfield_api",
        "scenario_mcp": "scenario_api",
        "fal_mcp": "fal_api",
        "kling_mcp": "kling_api",
    }

    def test_mcp_specs_registered_and_isolated_from_http_and_team(self):
        self.assertEqual(set(MCP_MODES), set(self.EXPECTED))
        self.assertTrue(MCP_MODES.isdisjoint(HTTP_MODES))
        self.assertTrue(MCP_MODES.isdisjoint(TEAM_MODES))
        for mode, personal in self.EXPECTED.items():
            with self.subTest(mode=mode):
                spec = SPECS[mode]
                self.assertEqual(spec["group"], GENAI)
                self.assertEqual(spec["method"], "SUBSCRIPTION")
                self.assertTrue(is_mcp(mode))
                self.assertTrue(is_native_signin(mode))
                self.assertFalse(uses_key(mode))
                self.assertEqual(service_mode(mode), personal)
                self.assertEqual(mcp_mode(personal), mode)
                self.assertTrue(team_mode(personal).endswith("_team"))
                self.assertEqual(billing_label(mode), "Subscription")
                self.assertTrue(spec["mcp_url"].startswith("https://"))
                self.assertTrue(spec["mcp_hosts"])
                self.assertIn("SUBSCRIPTION", methods(GENAI, spec["provider"]))
                self.assertIn("API_KEY", methods(GENAI, spec["provider"]))

    def test_studio_model_options_hides_unconnected_mcp_and_exposes_connected_mcp(self):
        unconnected = studio_state.model_options("3D", [], {})
        # No duplicate unconnected placeholder entries for tripo_mcp / meshy_mcp / fal_mcp
        tripo_rows = [r for r in unconnected if r["id"] == "P2-20260801"]
        self.assertEqual(len(tripo_rows), 1)
        self.assertEqual(tripo_rows[0]["connection"], "")

        rec = {"id": "mcp-tripo-1", "mode": "tripo_mcp", "name": "My Tripo Sub", "provider": "TRIPO", "method": "SUBSCRIPTION"}
        health = {"mcp-tripo-1": api_connections.CheckResult("verified", "Connected", True, SPECS["tripo_mcp"]["models"])}
        connected = studio_state.model_options("3D", [rec], health)
        mcp_row = next(r for r in connected if r["connection"] == "mcp-tripo-1" and r["id"] == "P2-20260801")
        self.assertTrue(mcp_row["ready"])
        self.assertTrue(mcp_row["verified"])
        self.assertEqual(mcp_row["mode"], "tripo_api")
        self.assertEqual(mcp_row["account"], "My Tripo Sub")
        self.assertFalse(mcp_row["team"])


class McpOAuthProtocolTests(unittest.TestCase):
    def test_discover_rejects_foreign_host_for_ssrf_safety(self):
        def evil_http(url, *, allowed_hosts, method="GET", body=None, headers=None, timeout=30, accept=(200, 201)):
            if method == "POST":
                return 401, {"www-authenticate": 'Bearer resource_metadata="https://evil.example.invalid/.well-known/prm"'}, b"", ""
            if url.endswith("/.well-known/oauth-protected-resource/mcp"):
                doc = {"resource": "https://msapi.tripo3d.ai/mcp", "authorization_servers": ["https://evil.example.invalid"]}
                return 200, {}, json.dumps(doc).encode(), ""
            return 404, {}, b"", ""

        with self.assertRaises(mcp_client.McpError):
            mcp_oauth.discover("https://msapi.tripo3d.ai/mcp", frozenset({"msapi.tripo3d.ai", "oauth.tripo3d.ai"}),
                               http_call=evil_http)

    def test_discover_and_register_and_full_loopback_pkce_signin(self):
        hosts = frozenset({"mcp.meshy.ai", "api.meshy.ai", "www.meshy.ai"})
        reg_seen = {}
        token_seen = {}

        def fake_http(url, *, allowed_hosts, method="GET", body=None, headers=None, timeout=30, accept=(200, 201)):
            if url == "https://mcp.meshy.ai/mcp" and method == "POST":
                return 401, {"www-authenticate": 'Bearer resource_metadata="https://mcp.meshy.ai/.well-known/oauth-protected-resource/mcp"'}, b"", ""
            if url == "https://mcp.meshy.ai/.well-known/oauth-protected-resource/mcp":
                return 200, {}, json.dumps({"resource": "https://mcp.meshy.ai/mcp", "authorization_servers": ["https://api.meshy.ai"]}).encode(), ""
            if url == "https://api.meshy.ai/.well-known/oauth-authorization-server":
                return 200, {}, json.dumps({
                    "issuer": "https://api.meshy.ai",
                    "authorization_endpoint": "https://www.meshy.ai/oauth/authorize",
                    "token_endpoint": "https://api.meshy.ai/openapi/oauth/token",
                    "registration_endpoint": "https://api.meshy.ai/openapi/oauth/register",
                    "authorization_response_iss_parameter_supported": True,
                    "token_endpoint_auth_methods_supported": ["none"],
                    "scopes_supported": ["openid", "offline_access"],
                }).encode(), ""
            if url == "https://api.meshy.ai/openapi/oauth/register":
                reg_seen.update(json.loads(body))
                return 201, {}, json.dumps({"client_id": "dyn-client-123", "token_endpoint_auth_method": "none"}).encode(), ""
            if url == "https://api.meshy.ai/openapi/oauth/token":
                token_seen.update(urllib.parse.parse_qs(body.decode("utf-8")))
                return 200, {}, json.dumps({"access_token": "acc_live_999", "refresh_token": "ref_live_888", "expires_in": 3600}).encode(), ""
            return 404, {}, b"", ""

        def fake_mcp(url, raw_body, headers, *, allowed_hosts, timeout=120, on_sse_message=None, cancel=None):
            req = json.loads(raw_body)
            self.assertEqual(headers["Authorization"], "Bearer acc_live_999")
            if req["method"] == "initialize":
                return 200, {"content-type": "application/json", "mcp-session-id": "sess-1"}, json.dumps({
                    "jsonrpc": "2.0", "id": req["id"], "result": {"protocolVersion": "2025-03-26", "serverInfo": {"name": "meshy"}},
                }).encode()
            if req["method"] == "notifications/initialized":
                return 202, {}, b""
            if req["method"] == "tools/list":
                return 200, {"content-type": "application/json"}, json.dumps({
                    "jsonrpc": "2.0", "id": req["id"], "result": {"tools": [{"name": "text_to_3d_preview", "inputSchema": {"properties": {"prompt": {"type": "string"}}}}]},
                }).encode()
            raise AssertionError(req)

        def fake_browser(auth_url):
            parsed = urllib.parse.urlsplit(auth_url)
            qs = urllib.parse.parse_qs(parsed.query)
            self.assertEqual(parsed.hostname, "www.meshy.ai")
            self.assertEqual(qs["code_challenge_method"], ["S256"])
            redirect = qs["redirect_uri"][0]
            state = qs["state"][0]

            def callback():
                # 1. Mismatched state is rejected cleanly (303 -> /mismatch, HTTP 400)
                bad = f"{redirect}?code=bad&state=wrong&iss=https://api.meshy.ai"
                try:
                    urllib.request.urlopen(bad, timeout=5).read()
                except urllib.error.HTTPError as err:
                    assert err.code == 400
                # 2. Valid callback with state + iss succeeds
                good = f"{redirect}?code=authcode-xyz&state={state}&iss=https://api.meshy.ai"
                urllib.request.urlopen(good, timeout=5).read()

            threading.Thread(target=callback, daemon=True).start()
            return True

        rec = {"id": "11111111-1111-1111-1111-111111111111", "mode": "meshy_mcp", "name": "Meshy Sub", "provider": "MESHY", "method": "SUBSCRIPTION"}
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(mcp_store, "save_bundle", return_value=True):
                msg, ok = mcp_sessions.sign_in(rec, tmp, opener=fake_browser, http_call=fake_http, mcp_transport=fake_mcp)
        try:
            self.assertTrue(ok, msg)
            self.assertIn("1 MCP tool", str(msg))
            self.assertNotIn("1 MCP tools", str(msg))
            self.assertEqual(reg_seen["client_name"], "Angelo")
            self.assertEqual(token_seen["code"], ["authcode-xyz"])
            self.assertTrue(token_seen["code_verifier"][0])
            self.assertTrue(mcp_sessions.connection_ready(rec))
            self.assertEqual(len(mcp_sessions.cached_tools(rec["id"])), 1)
            handle = mcp_sessions.token_handle(rec["id"])
            self.assertEqual(handle.redact("leak acc_live_999 and ref_live_888"), "leak [REDACTED] and [REDACTED]")
        finally:
            mcp_sessions.forget(rec["id"])
            self.assertFalse(mcp_sessions.connection_ready(rec))


class McpClientAndMediaTests(unittest.TestCase):
    def test_client_handles_401_refresh_404_session_reset_and_sse_progress(self):
        tokens = FakeTokens()
        calls = []
        progress_seen = []

        def transport(url, raw_body, headers, *, allowed_hosts, timeout=120, on_sse_message=None, cancel=None):
            req = json.loads(raw_body)
            calls.append((req["method"], headers["Authorization"], headers.get("Mcp-Session-Id", "")))
            if req["method"] == "initialize":
                sid = f"s-{len(calls)}"
                return 200, {"content-type": "application/json", "mcp-session-id": sid}, json.dumps({
                    "jsonrpc": "2.0", "id": req["id"], "result": {"protocolVersion": "2025-03-26", "serverInfo": {}},
                }).encode()
            if req["method"] == "notifications/initialized":
                return 202, {}, b""
            if req["method"] == "tools/call":
                if headers["Authorization"] == "Bearer tok_initial_secret":
                    raise mcp_client.McpAuthError("token expired", status=401)
                if headers.get("Mcp-Session-Id") == "s-1":
                    raise mcp_client.McpSessionExpired("session gone", status=404)
                prog_msg = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 50, "total": 100}}
                if on_sse_message:
                    on_sse_message(prog_msg)
                reply_msg = {"jsonrpc": "2.0", "id": req["id"], "result": {"content": [{"type": "text", "text": '{"ok": true}'}]}}
                sse = f"data: {json.dumps(prog_msg)}\n\ndata: {json.dumps(reply_msg)}\n\n".encode("utf-8")
                return 200, {"content-type": "text/event-stream"}, sse
            raise AssertionError(req)

        client = mcp_client.McpClient("https://msapi.tripo3d.ai/mcp", {"msapi.tripo3d.ai"}, tokens, transport=transport)
        out = client.call_tool("text_to_model", {"prompt": "vase"}, on_progress=progress_seen.append)
        self.assertEqual(tokens.refresh_calls, 1)
        self.assertEqual(out["json_objects"], [{"ok": True}])
        self.assertEqual(progress_seen, [{"progress": 50, "total": 100}])

    def test_mcp_media_end_to_end_3d_image_and_video(self):
        png_bytes = _tiny_png()
        glb_bytes = _tiny_glb()
        mp4_bytes = _tiny_mp4()

        # 1. Async 3D (Tripo MCP): submit returns task_id -> poll returns GLB URL -> verified model.glb saved.
        rec_3d = {"id": "cid-3d", "mode": "tripo_mcp", "name": "Tripo MCP", "provider": "TRIPO", "method": "SUBSCRIPTION"}
        health_3d = api_connections.CheckResult("verified", "Connected", True, SPECS["tripo_mcp"]["models"])
        binding_3d = generative.bind_mcp_generation(rec_3d, health_3d, FakeTokens(), "scope-3d")
        self.assertTrue(binding_3d.mcp)
        self.assertFalse(binding_3d.team)

        poll_n = {"count": 0}
        def mcp_3d(url, raw_body, headers, *, allowed_hosts, timeout=120, on_sse_message=None, cancel=None):
            req = json.loads(raw_body)
            if req["method"] == "initialize":
                return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"protocolVersion": "2025-03-26"}}).encode()
            if req["method"] == "notifications/initialized":
                return 202, {}, b""
            if req["method"] == "tools/list":
                return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"tools": [
                    {"name": "text_to_model", "inputSchema": {"properties": {"prompt": {"type": "string"}, "model_version": {"type": "string"}, "face_limit": {"type": "integer"}}}},
                    {"name": "get_task", "inputSchema": {"properties": {"task_id": {"type": "string"}}}},
                ]}}).encode()
            if req["method"] == "tools/call":
                name = req["params"]["name"]
                if name == "text_to_model":
                    self.assertEqual(req["params"]["arguments"]["face_limit"], 5000)
                    return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {
                        "content": [{"type": "text", "text": json.dumps({"task_id": "t-99", "status": "queued"})}]
                    }}).encode()
                poll_n["count"] += 1
                if poll_n["count"] == 1:
                    body = {"task_id": "t-99", "status": "running", "progress": 40}
                else:
                    body = {"task_id": "t-99", "status": "succeeded", "output": {"pbr_model": "https://cdn.example.com/mug.glb"}}
                return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {
                    "content": [{"type": "text", "text": json.dumps(body)}]
                }}).encode()
            raise AssertionError(req)

        def download(url, **kwargs):
            if url.endswith(".glb"):
                return glb_bytes
            if url.endswith(".mp4"):
                return mp4_bytes
            return png_bytes

        events = []
        with tempfile.TemporaryDirectory() as tmp:
            res = mcp_media.generate(
                binding_3d, "3D", "P2-20260801", "a ceramic mug", {"polycount": 5000}, [], Path(tmp),
                events.append, threading.Event(), transport=download, mcp_transport=mcp_3d, poll_interval=0.01,
            )
            self.assertEqual(res["status"], "ready")
            self.assertEqual(res["files"], ["model.glb"])
            self.assertEqual((Path(tmp) / "model.glb").read_bytes(), glb_bytes)

        # 2. Inline base64 Image (Magnific MCP): direct completion without polling.
        rec_img = {"id": "cid-img", "mode": "magnific_mcp", "name": "Magnific MCP", "provider": "MAGNIFIC", "method": "SUBSCRIPTION"}
        health_img = api_connections.CheckResult("verified", "Connected", True, SPECS["magnific_mcp"]["models"])
        binding_img = generative.bind_mcp_generation(rec_img, health_img, FakeTokens(), "scope-img")
        def mcp_img(url, raw_body, headers, *, allowed_hosts, timeout=120, on_sse_message=None, cancel=None):
            req = json.loads(raw_body)
            if req["method"] == "initialize":
                return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"protocolVersion": "2025-03-26"}}).encode()
            if req["method"] == "notifications/initialized":
                return 202, {}, b""
            if req["method"] == "tools/list":
                return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"tools": [
                    {"name": "upscale_precision", "inputSchema": {"properties": {"image": {"type": "string"}, "scale_factor": {"type": "integer"}}}},
                ]}}).encode()
            if req["method"] == "tools/call":
                self.assertEqual(req["params"]["arguments"]["scale_factor"], 2)
                return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {
                    "content": [{"type": "image", "data": base64.b64encode(png_bytes).decode("ascii"), "mimeType": "image/png"}]
                }}).encode()
            raise AssertionError(req)

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "in.png"
            src.write_bytes(png_bytes)
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()
            res = mcp_media.generate(
                binding_img, "IMAGE", "magnific-upscale-precision", "", {"scale_factor": 2}, [{"path": str(src)}],
                out_dir, lambda _e: None, threading.Event(), transport=download, mcp_transport=mcp_img,
            )
            self.assertEqual(res["files"], ["image-1.png"])
            self.assertEqual((out_dir / "image-1.png").read_bytes(), png_bytes)

        # 3. Video via fal MCP + start_work dispatch check.
        rec_vid = {"id": "cid-vid", "mode": "fal_mcp", "name": "fal MCP", "provider": "FAL", "method": "SUBSCRIPTION"}
        health_vid = api_connections.CheckResult("verified", "Connected", True, SPECS["fal_mcp"]["models"])
        binding_vid = generative.bind_mcp_generation(rec_vid, health_vid, FakeTokens(), "scope-vid")
        work = studio_service_routes.start_work(
            {"kind": "VIDEO", "model_id": "happy-wan", "prompt": "candle"}, binding_vid, {"duration": 2, "resolution": "480p"}, {}, download
        )
        self.assertIsNotNone(work)
        def mcp_vid(url, raw_body, headers, *, allowed_hosts, timeout=120, on_sse_message=None, cancel=None):
            req = json.loads(raw_body)
            if req["method"] == "initialize":
                return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"protocolVersion": "2025-03-26"}}).encode()
            if req["method"] == "notifications/initialized":
                return 202, {}, b""
            if req["method"] == "tools/list":
                return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"tools": [
                    {"name": "generate", "inputSchema": {"properties": {"endpoint_id": {"type": "string"}, "input": {"type": "object"}}}},
                ]}}).encode()
            if req["method"] == "tools/call":
                self.assertEqual(req["params"]["arguments"]["endpoint_id"], "alibaba/happy-wan/text-to-video")
                return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {
                    "structuredContent": {"video": {"url": "https://cdn.example.com/clip.mp4"}}
                }}).encode()
            raise AssertionError(req)

        with tempfile.TemporaryDirectory() as tmp:
            res = mcp_media.generate(
                binding_vid, "VIDEO", "happy-wan", "warm candle", {"duration": 2, "resolution": "480p"}, {},
                Path(tmp), lambda _e: None, threading.Event(), transport=download, mcp_transport=mcp_vid,
            )
            self.assertEqual(res["files"], ["video.mp4"])
            self.assertEqual((Path(tmp) / "video.mp4").read_bytes(), mp4_bytes)


class McpAuditRegressionTests(unittest.TestCase):
    def test_mcp_store_roundtrip_background_guard_erase_and_windows_compaction(self):
        cid = "22222222-2222-2222-2222-222222222222"
        rec = {"id": cid, "mode": "tripo_mcp", "name": "Tripo Sub", "provider": "TRIPO", "method": "SUBSCRIPTION"}
        vault = {}
        erase_calls = []

        class FakeBackend:
            name = "FakeKeychain"
            def probe(self):
                return ""
            def read(self, account, *, interactive=False):
                return vault.get(account, "")
            def write(self, account, secret, label, *, interactive=False):
                vault[account] = secret
                return True
            def delete(self, account, *, interactive=False):
                vault.pop(account, None)
                return True
            def erase(self, account, *, interactive=False):
                erase_calls.append(account)
                vault.pop(account, None)
                return True

        backend = FakeBackend()
        with tempfile.TemporaryDirectory() as tmp:
            mcp_store.configure(background=True)
            self.assertFalse(mcp_store.save_bundle(rec, tmp, {"access_token": "a"}))
            self.assertIsNone(mcp_store.load_bundle(rec, tmp))
            mcp_store.configure(background=False)
            self.assertTrue(mcp_store.save_bundle(rec, tmp, {"access_token": "acc_1", "refresh_token": "ref_1"}, backend=backend))
            loaded = mcp_store.load_bundle(rec, tmp, backend=backend)
            self.assertEqual(loaded["access_token"], "acc_1")
            self.assertEqual(loaded["refresh_token"], "ref_1")
            # >2400B compaction drops short-lived access_token when refresh_token exists
            big = {"access_token": "x" * 2600, "refresh_token": "ref_keep", "client_id": "cid"}
            self.assertTrue(mcp_store.save_bundle(rec, tmp, big, backend=backend))
            compacted = mcp_store.load_bundle(rec, tmp, backend=backend)
            self.assertEqual(compacted.get("access_token", ""), "")
            self.assertEqual(compacted["refresh_token"], "ref_keep")
            # macOS approval fallback calls erase() when delete() raises KeyStoreError("approval", ...)
            def approval_delete(account, *, interactive=False):
                raise mcp_store.KeyStoreError("approval", "approval required")
            backend.delete = approval_delete
            self.assertTrue(mcp_store.delete_bundle_sync(cid, tmp, backend=backend))
            self.assertEqual(len(erase_calls), 1)
            self.assertIsNone(mcp_store.load_bundle(rec, tmp, backend=backend))

    def test_scope_digest_not_double_hashed_and_policy_refusal_clears_mcp(self):
        cid = "33333333-3333-3333-3333-333333333333"
        rec = {"id": cid, "mode": "tripo_mcp", "name": "Tripo Sub", "provider": "TRIPO", "method": "SUBSCRIPTION"}
        handle = mcp_sessions.McpTokenHandle(
            rec, "", {"access_token": "acc_x", "token_endpoint": "https://oauth.tripo3d.ai/oauth2/token", "session_nonce": "nonce-abc"},
        )
        health = api_connections.CheckResult("verified", "Connected", True, SPECS["tripo_mcp"]["models"])
        with mcp_sessions._LOCK:
            mcp_sessions._HANDLES[cid] = handle
            mcp_sessions._HEALTH[cid] = health
        try:
            class FakeUI:
                def connections(self):
                    return type("S", (), {"records": {cid: rec}})()
                def connection_health(self):
                    return {cid: health}
                def api_key_for(self, _r):
                    return ""
                def team_provider_session(self, _r):
                    return None
                def team_active_record(self, _m):
                    return None
            with mock.patch("angelo_agent.ui", FakeUI(), create=True):
                binding = connection_access.generation_binding(cid)
                self.assertIsNotNone(binding)
                self.assertEqual(binding.scope_digest(), handle.scope_digest())
                self.assertEqual(connection_access.scope_digest(cid), binding.scope_digest())
                # Managed policy forbidding personal media must refuse sign-in/status and clear MCP sessions
                refused_policy = managed_policy.Policy(allow_personal_media_connections=False)
                with mock.patch.object(managed_policy, "current", return_value=refused_policy):
                    msg, ok = mcp_sessions.sign_in(rec, "/tmp")
                    self.assertFalse(ok)
                    self.assertIn("organization", str(msg).lower())
                    connection_access.end_refused(FakeUI())
                    self.assertIsNone(mcp_sessions.token_handle(cid))
        finally:
            mcp_sessions.forget(cid)

    def test_oauth_url_validation_issuer_check_and_error_formatting(self):
        hosts = frozenset({"mcp.meshy.ai", "api.meshy.ai"})
        for bad in (
            "https://api.meshy.ai/auth#frag",
            "https://api.meshy.ai/auth?code=1",
            "https://api.meshy.ai/a/../b",
            "https://api.meshy.ai/bad space",
            "https://evil.example/auth",
        ):
            with self.assertRaises(mcp_client.McpError, msg=bad):
                mcp_oauth.require_host(bad, hosts)
        # RFC 8414 §3.3 issuer mismatch rejected
        def mismatch_http(url, *, allowed_hosts, method="GET", body=None, headers=None, timeout=30, accept=(200, 201)):
            if method == "POST":
                return 401, {}, b"", ""
            if "oauth-protected-resource" in url:
                return 200, {}, json.dumps({"authorization_servers": ["https://api.meshy.ai"]}).encode(), ""
            return 200, {}, json.dumps({
                "issuer": "https://evil.meshy.ai",
                "authorization_endpoint": "https://api.meshy.ai/authorize",
                "token_endpoint": "https://api.meshy.ai/token",
            }).encode(), ""
        with self.assertRaises(mcp_client.McpError):
            mcp_oauth.discover("https://mcp.meshy.ai/mcp", hosts, http_call=mismatch_http)
        # McpError status field formats cleanly instead of literal {status}
        err = mcp_client.McpError("Server failed (HTTP {status}).", status=502)
        self.assertIn("502", str(err))
        self.assertNotIn("{status}", str(err))

    def test_loopback_listener_closed_on_cancel_and_stale_signin_not_published(self):
        cid = "44444444-4444-4444-4444-444444444444"
        rec = {"id": cid, "mode": "tripo_mcp", "name": "Tripo Sub", "provider": "TRIPO", "method": "SUBSCRIPTION"}
        opened_port = {}
        def cancelling_browser(auth_url):
            redir = urllib.parse.parse_qs(urllib.parse.urlsplit(auth_url).query)["redirect_uri"][0]
            opened_port["port"] = urllib.parse.urlsplit(redir).port
            mcp_sessions.forget(cid)
            return True
        def fake_http(url, *, allowed_hosts, method="GET", body=None, headers=None, timeout=30, accept=(200, 201)):
            if method == "POST" and url.endswith("/mcp"):
                return 401, {}, b"", ""
            if "oauth-protected-resource" in url:
                return 200, {}, json.dumps({"authorization_servers": ["https://oauth.tripo3d.ai"]}).encode(), ""
            if "oauth-authorization-server" in url:
                return 200, {}, json.dumps({
                    "issuer": "https://oauth.tripo3d.ai",
                    "authorization_endpoint": "https://oauth.tripo3d.ai/auth",
                    "token_endpoint": "https://oauth.tripo3d.ai/token",
                    "registration_endpoint": "https://oauth.tripo3d.ai/register",
                    "token_endpoint_auth_methods_supported": ["none"],
                }).encode(), ""
            return 201, {}, json.dumps({"client_id": "c-1", "token_endpoint_auth_method": "none"}).encode(), ""
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(mcp_store, "save_bundle") as save_mock:
                msg, ok = mcp_sessions.sign_in(rec, tmp, opener=cancelling_browser, http_call=fake_http)
                self.assertFalse(ok)
                save_mock.assert_not_called()
        self.assertFalse(mcp_sessions.connection_ready(rec))
        # Verify loopback socket was actually closed (connect refuses)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            self.assertNotEqual(probe.connect_ex(("127.0.0.1", opened_port["port"])), 0)

    def test_sse_incremental_breaks_on_reply_and_handles_large_line(self):
        big_text = "A" * 80000
        reply = {"jsonrpc": "2.0", "id": 7, "result": {"content": [{"type": "text", "text": big_text}]}}
        chunk1 = f"data: {json.dumps({'jsonrpc': '2.0', 'method': 'notifications/progress', 'params': {'progress': 1}})}\n\n".encode()
        chunk2 = f"data: {json.dumps(reply)}\n\n".encode()

        class HangingKeepaliveResp:
            def __init__(self):
                self._buf = io.BytesIO(chunk1 + chunk2)
                self.read_after_reply = False
            def readline(self, n=-1):
                data = self._buf.readline(n)
                if not data:
                    self.read_after_reply = True
                return data

        resp = HangingKeepaliveResp()
        prog = []
        raw = mcp_client._read_sse_stream(resp, req_id=7, on_sse_message=prog.append, deadline=time.monotonic() + 5.0)
        self.assertFalse(resp.read_after_reply)
        self.assertEqual(len(prog), 2)
        msgs = mcp_client.parse_sse_messages(raw)
        self.assertEqual(msgs[-1]["result"]["content"][0]["text"], big_text)

    def test_fit_arguments_aliases_structured_video_meshy_refine_and_scenario_basic(self):
        # Alias priority: fal_mcp 'model' prop gets endpoint_id (not synthetic 'happy-wan')
        endpoint_id, fal_body = mcp_media_args.fal_endpoint_and_body(
            "VIDEO", "happy-wan", "sunset", {"duration": 5},
            video_inputs={"first": "https://cdn.example.com/start.png", "last": "", "references": [], "videos": []},
        )
        self.assertEqual(endpoint_id, "alibaba/happy-wan/image-to-video")
        self.assertEqual(fal_body["start_image_url"], "https://cdn.example.com/start.png")
        tool_fal = {"name": "generate", "inputSchema": {"properties": {"model": {"type": "string"}, "input": {"type": "object"}}}}
        built = mcp_media_args.fit_arguments(tool_fal, {"model": "happy-wan", "endpoint_id": endpoint_id, "input_body": fal_body})
        self.assertEqual(built["model"], "alibaba/happy-wan/image-to-video")
        self.assertEqual(built["input"]["start_image_url"], "https://cdn.example.com/start.png")
        # Scenario 'model' prop gets provider_model_id (scenario_model_id), not synthetic slug
        tool_sc = {"name": "generate_image", "inputSchema": {"properties": {"model": {"type": "string"}, "prompt": {"type": "string"}}}}
        built_sc = mcp_media_args.fit_arguments(tool_sc, {"model": "scenario-custom", "provider_model_id": "model_real_xyz", "prompt": "castle"})
        self.assertEqual(built_sc["model"], "model_real_xyz")
        # Scenario Basic-prefixed secret decoding
        b64 = base64.b64encode(b"api_abc:sec_xyz").decode("ascii")
        self.assertEqual(connection_form.combine_credential("scenario_api", f"Basic {b64}", ""), "api_abc:sec_xyz")
        # Rank-3 prose URLs are NOT harvested as generated outputs; input/status URLs are skipped
        res_active = {"json_objects": [{"status": "running", "input_image": "https://cdn.example.com/in.png"}],
                      "urls": ["https://docs.example.com/help"]}
        self.assertEqual(mcp_media_args.extract_media_urls(res_active, "IMAGE"), [])
        # Resume handle validation + providers_page_model MCP 401 -> Sign-in expired
        self.assertTrue(studio_service_routes.has_resumable_handle({"mcp_task": {"task_id": "t-1", "mode": "tripo_mcp"}}))
        self.assertEqual(studio_service_routes.expected_resume_service({"mcp_task": {"task_id": "t-1", "mode": "tripo_mcp"}}), "tripo_api")
        rec = {"id": "c-mcp", "mode": "tripo_mcp", "name": "Tripo", "provider": "TRIPO", "method": "SUBSCRIPTION"}
        label, tone, spin = providers_page_model.readiness(False, "HTTP 401 unauthorized", GENAI, False, "tripo_mcp")
        self.assertEqual((label, tone, spin), ("Sign-in expired", "amber", False))
        fix = providers_page_model._fix((label, tone), rec, None)
        self.assertEqual(fix[0], "Sign in again")
        self.assertEqual(fix[1], "reconnect")
        # take_form_secret must never leave a stale binding when RNA update hooks fire on field clear
        class ReactiveOp:
            group, provider, method, connection_id, workspace_id, region = "CODING", "ANTHROPIC", "API_KEY", "", "", ""
            def __init__(self):
                object.__setattr__(self, "_k", "sk-ant-123")
                object.__setattr__(self, "_s", "")
            @property
            def api_key(self):
                return self._k
            @api_key.setter
            def api_key(self, v):
                object.__setattr__(self, "_k", v)
                connection_form.new_connection_api_key_changed(self, None)
            @property
            def api_secret(self):
                return self._s
            @api_secret.setter
            def api_secret(self, v):
                object.__setattr__(self, "_s", v)
                connection_form.new_connection_api_key_changed(self, None)
        op = ReactiveOp()
        bound, secret, cleared = connection_form.take_form_secret(op)
        self.assertIs(bound, connection_form._UNSET)
        self.assertEqual((secret, cleared), ("sk-ant-123", ""))
        self.assertNotIn(connection_form._form_token(op), connection_form._form_bindings)

    def test_live_provider_contracts_cookies_errors_tripo_export_meshy_download_magnific_upload(self):
        # 1. Sticky ALB cookies replayed after initialize; MCP-Protocol-Version omitted on initialize; JSON isError formatted.
        seen_headers = []
        def transport(url, body, headers, timeout, **kw):
            seen_headers.append(dict(headers))
            req = json.loads(body.decode("utf-8"))
            method = req.get("method")
            if method == "initialize":
                return (
                    200,
                    {"content-type": "application/json", "mcp-session-id": "sess-tripo",
                     "set-cookie": ["AWSALB=alb123; Path=/; HttpOnly", "AWSALBCORS=alb123; Path=/"]},
                    json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"protocolVersion": "2025-03-26", "serverInfo": {"name": "Tripo"}}}).encode(),
                )
            if method == "notifications/initialized":
                return 202, {"mcp-session-id": "sess-tripo"}, b""
            return (
                200,
                {"content-type": "application/json", "mcp-session-id": "sess-tripo"},
                json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": json.dumps({"error": {"code": "entitlement_rejected", "message": "Upgrade required for model_export"}})}],
                }}).encode(),
            )
        tokens = type("T", (), {"access_token": lambda self, force_refresh=False: "tok", "redact": lambda self, s: s})()
        client = mcp_client.McpClient("https://msapi.tripo3d.ai/mcp", frozenset({"msapi.tripo3d.ai"}), tokens, transport=transport)
        client.initialize()
        self.assertNotIn("MCP-Protocol-Version", seen_headers[0])
        with self.assertRaises(mcp_client.McpError) as ctx:
            client.call_tool("tripo_export_model", {"source_model_id": "m-1"})
        self.assertIn("Upgrade required for model_export", str(ctx.exception))
        self.assertNotIn('{"error"', str(ctx.exception))
        self.assertEqual(seen_headers[-1].get("MCP-Protocol-Version"), "2025-03-26")
        self.assertIn("AWSALB=alb123", seen_headers[-1].get("Cookie", ""))
        self.assertIn("AWSALBCORS=alb123", seen_headers[-1].get("Cookie", ""))

        # 2. Tripo live generate -> poll -> tripo_export_model -> tripo_get_model_export -> GLB download.
        chunk = b'{"asset":{"version":"2.0"}} '
        glb_bytes = b"glTF" + (2).to_bytes(4, "little") + (20 + len(chunk)).to_bytes(4, "little") + len(chunk).to_bytes(4, "little") + b"JSON" + chunk
        tripo_tools = [
            {"name": "tripo_text_to_model", "inputSchema": {"properties": {"idempotency_key": {"type": "string"}, "family": {"type": "string"}, "model_version": {"type": "string"}, "prompt_text": {"type": "string"}, "texture": {"type": "boolean"}, "pbr": {"type": "boolean"}}}},
            {"name": "tripo_get_model_task", "inputSchema": {"properties": {"task_id": {"type": "string"}}}},
            {"name": "tripo_export_model", "inputSchema": {"properties": {"idempotency_key": {"type": "string"}, "source_model_id": {"type": "string"}, "format": {"type": "string"}}}},
            {"name": "tripo_get_model_export", "inputSchema": {"properties": {"export_id": {"type": "string"}}}},
        ]
        tripo_calls = []
        def tripo_transport(url, body, headers, timeout, **kw):
            req = json.loads(body.decode("utf-8"))
            m = req.get("method")
            if m == "initialize":
                return 200, {"content-type": "application/json", "mcp-session-id": "s1"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"protocolVersion": "2025-03-26"}}).encode()
            if m == "notifications/initialized":
                return 202, {"mcp-session-id": "s1"}, b""
            if m == "tools/list":
                return 200, {"content-type": "application/json", "mcp-session-id": "s1"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"tools": tripo_tools}}).encode()
            tname, targs = req["params"]["name"], req["params"]["arguments"]
            tripo_calls.append((tname, targs))
            if tname == "tripo_text_to_model":
                out = {"task_id": "tk-1", "status": "queued"}
            elif tname == "tripo_get_model_task":
                out = {"task_id": "tk-1", "status": "succeeded", "model_ids": ["mod-99"]}
            elif tname == "tripo_export_model":
                out = {"export_id": "exp-77", "status": "succeeded"}
            else:
                out = {"export_id": "exp-77", "download_url": "https://cdn.tripo3d.ai/out/model.glb"}
            return 200, {"content-type": "application/json", "mcp-session-id": "s1"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"structuredContent": out}}).encode()

        binding_tripo = type("B", (), {
            "connection_id": "c-tripo-live", "mode": "tripo_mcp", "service": "tripo_api",
            "model_ids": frozenset(m["id"] for m in SPECS["tripo_mcp"]["models"]), "_tokens": tokens,
        })()
        with tempfile.TemporaryDirectory() as tmp:
            res = mcp_media.generate(
                binding_tripo, "3D", "v3.1-20260211", "ceramic vase", {"texture": True}, [],
                Path(tmp), lambda _e: None, threading.Event(),
                transport=lambda u, **kw: glb_bytes, mcp_transport=tripo_transport, poll_interval=0.01,
            )
            self.assertEqual(res["files"], ["model.glb"])
            self.assertEqual([c[0] for c in tripo_calls], ["tripo_text_to_model", "tripo_get_model_task", "tripo_export_model", "tripo_get_model_export"])
            self.assertEqual(tripo_calls[0][1]["family"], "hd")
            self.assertEqual(tripo_calls[2][1]["source_model_id"], "mod-99")
            self.assertEqual(tripo_calls[2][1]["format"], "glb")

        # 3. Meshy download_model(consumer="dcc:blender") preferred over get_task preview_glb_url.
        meshy_tools = [
            {"name": "text_to_3d_preview", "inputSchema": {"properties": {"request_id": {"type": "string"}, "prompt": {"type": "string"}, "ai_model": {"type": "string", "enum": ["meshy-6", "latest"]}}}},
            {"name": "get_task", "inputSchema": {"properties": {"task_id": {"type": "string"}, "wait_seconds": {"type": "integer"}}}},
            {"name": "download_model", "inputSchema": {"properties": {"task_id": {"type": "string"}, "format": {"type": "string"}, "consumer": {"type": "string"}}}},
        ]
        meshy_calls = []
        def meshy_transport(url, body, headers, timeout, **kw):
            req = json.loads(body.decode("utf-8"))
            m = req.get("method")
            if m == "initialize":
                return 200, {"content-type": "application/json", "mcp-session-id": "sm"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"protocolVersion": "2025-03-26"}}).encode()
            if m == "notifications/initialized":
                return 202, {"mcp-session-id": "sm"}, b""
            if m == "tools/list":
                return 200, {"content-type": "application/json", "mcp-session-id": "sm"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"tools": meshy_tools}}).encode()
            tname, targs = req["params"]["name"], req["params"]["arguments"]
            meshy_calls.append((tname, targs))
            if tname == "text_to_3d_preview":
                out = {"task_id": "mt-1", "status": "PENDING"}
            elif tname == "get_task":
                out = {"task_id": "mt-1", "status": "SUCCEEDED", "preview_glb_url": "https://restricted.meshy.ai/forbidden.glb"}
            else:
                out = {"url": "https://assets.meshy.ai/signed/barrel.glb"}
            return 200, {"content-type": "application/json", "mcp-session-id": "sm"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"structuredContent": out}}).encode()

        downloaded_urls = []
        binding_meshy = type("B", (), {
            "connection_id": "c-meshy-live", "mode": "meshy_mcp", "service": "meshy_api",
            "model_ids": frozenset(m["id"] for m in SPECS["meshy_mcp"]["models"]), "_tokens": tokens,
        })()
        with tempfile.TemporaryDirectory() as tmp:
            res = mcp_media.generate(
                binding_meshy, "3D", "meshy-7.1", "wooden barrel", {"texture": False}, [],
                Path(tmp), lambda _e: None, threading.Event(),
                transport=lambda u, **kw: (downloaded_urls.append(u), glb_bytes)[1],
                mcp_transport=meshy_transport, poll_interval=0.01,
            )
            self.assertEqual(res["files"], ["model.glb"])
            self.assertEqual(downloaded_urls, ["https://assets.meshy.ai/signed/barrel.glb"])
            self.assertTrue(meshy_calls[0][1]["request_id"])
            self.assertEqual(meshy_calls[0][1]["ai_model"], "latest")
            self.assertEqual(meshy_calls[2], ("download_model", {"task_id": "mt-1", "format": "glb", "consumer": "dcc:blender"}))

    def test_tripo_image_to_3d_upload_grant_object_key_headers_and_fail_fast(self):
        """Tripo Studio (MCP) image-to-3D extracts object_key + upload_headers (flat or nested), passes image_key
        exclusively for both v3.1 and P2 with empty prompt, and fails fast if the upload grant fails."""
        tokens = type("T", (), {"access_token": lambda self, force_refresh=False: "tok", "redact": lambda self, s: s})()
        chunk = b'{"asset":{"version":"2.0"}} '
        glb_bytes = b"glTF" + (2).to_bytes(4, "little") + (20 + len(chunk)).to_bytes(4, "little") + len(chunk).to_bytes(4, "little") + b"JSON" + chunk
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x00IEND\xaeB`\x82"
        tripo_tools = [
            {"name": "tripo_create_image_upload_grant", "inputSchema": {"properties": {
                "content_type": {"type": "string"}, "size_bytes": {"type": "integer"}, "file_name": {"type": "string"},
            }}},
            {"name": "tripo_image_to_model", "inputSchema": {"properties": {
                "idempotency_key": {"type": "string"}, "family": {"type": "string"},
                "model_version": {"type": "string"}, "image_id": {"type": "string"},
                "image_key": {"type": "string"}, "prompt_text": {"type": "string"},
                "texture": {"type": "boolean"}, "pbr": {"type": "boolean"},
            }}},
            {"name": "tripo_get_model_task", "inputSchema": {"properties": {"task_id": {"type": "string"}}}},
            {"name": "tripo_export_model", "inputSchema": {"properties": {"idempotency_key": {"type": "string"}, "source_model_id": {"type": "string"}, "format": {"type": "string"}}}},
            {"name": "tripo_get_model_export", "inputSchema": {"properties": {"export_id": {"type": "string"}}}},
        ]
        for model_id, exp_family, exp_ver, nested in (
            ("v3.1-20260211", "hd", "v3.1-20260211", False),
            ("P2-20260801", "smart_mesh", "Nexus-v2.0-20260801", True),
        ):
            tripo_calls, put_reqs = [], []
            def mcp_transport(url, body, headers, timeout, _nested=nested, **kw):
                req = json.loads(body.decode("utf-8"))
                m = req.get("method")
                if m == "initialize":
                    return 200, {"content-type": "application/json", "mcp-session-id": "s1"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"protocolVersion": "2025-03-26"}}).encode()
                if m == "notifications/initialized":
                    return 202, {"mcp-session-id": "s1"}, b""
                if m == "tools/list":
                    return 200, {"content-type": "application/json", "mcp-session-id": "s1"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"tools": tripo_tools}}).encode()
                tname, targs = req["params"]["name"], req["params"]["arguments"]
                tripo_calls.append((tname, targs))
                if tname == "tripo_create_image_upload_grant":
                    grant = {
                        "upload_url": "https://uploads.tripo3d.ai/s3/signed-slot",
                        "object_key": "uploads/ref-abc123.png",
                        "upload_headers": {
                            "content-type": "image/png",
                            "x-amz-acl": "private",
                            "Host": "evil.example",
                            "Authorization": "Bearer leak",
                        },
                    }
                    out = {"grant": grant} if _nested else grant
                elif tname == "tripo_image_to_model":
                    # Mirror Tripo's real server validation: require exactly one of image_id or image_key.
                    if bool(targs.get("image_id")) == bool(targs.get("image_key")):
                        return 200, {"content-type": "application/json", "mcp-session-id": "s1"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {
                            "isError": True,
                            "content": [{"type": "text", "text": json.dumps({"error": {"code": "invalid_arguments", "message": "Pass exactly one of image_id or image_key."}})}],
                        }}).encode()
                    out = {"task_id": "tk-img-1", "status": "queued"}
                elif tname == "tripo_get_model_task":
                    out = {"task_id": "tk-img-1", "status": "succeeded", "model_ids": ["mod-img-1"]}
                elif tname == "tripo_export_model":
                    out = {"export_id": "exp-img-1", "status": "succeeded"}
                else:
                    out = {"export_id": "exp-img-1", "download_url": "https://cdn.tripo3d.ai/out/model.glb"}
                return 200, {"content-type": "application/json", "mcp-session-id": "s1"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"structuredContent": out}}).encode()

            def http_transport(url, **kw):
                if kw.get("method") == "PUT":
                    put_reqs.append((url, kw["headers"], kw["body"]))
                    return b""
                return glb_bytes

            binding = type("B", (), {
                "connection_id": f"c-tripo-img-{model_id}", "mode": "tripo_mcp", "service": "tripo_api",
                "model_ids": frozenset(m["id"] for m in SPECS["tripo_mcp"]["models"]), "_tokens": tokens,
            })()
            with tempfile.TemporaryDirectory() as tmp:
                ref = Path(tmp) / "ref.png"
                ref.write_bytes(png_bytes)
                res = mcp_media.generate(
                    binding, "3D", model_id, "", {"texture": True}, [{"path": str(ref)}],
                    Path(tmp), lambda _e: None, threading.Event(),
                    transport=http_transport, mcp_transport=mcp_transport, poll_interval=0.01,
                )
                self.assertEqual(res["files"], ["model.glb"])
                self.assertEqual([c[0] for c in tripo_calls], [
                    "tripo_create_image_upload_grant", "tripo_image_to_model",
                    "tripo_get_model_task", "tripo_export_model", "tripo_get_model_export",
                ])
                self.assertEqual(tripo_calls[0][1]["content_type"], "image/png")
                self.assertEqual(tripo_calls[0][1]["size_bytes"], len(png_bytes))
                self.assertEqual(tripo_calls[0][1]["file_name"], "angelo-ref.png")
                self.assertEqual(len(put_reqs), 1)
                self.assertEqual(put_reqs[0][0], "https://uploads.tripo3d.ai/s3/signed-slot")
                self.assertEqual(put_reqs[0][2], png_bytes)
                hdrs = put_reqs[0][1]
                self.assertEqual(hdrs.get("x-amz-acl"), "private")
                self.assertEqual([k for k in hdrs if k.lower() == "content-type"], ["content-type"])
                self.assertNotIn("Host", hdrs)
                self.assertNotIn("Authorization", hdrs)
                i2m = tripo_calls[1][1]
                self.assertEqual(i2m["image_key"], "uploads/ref-abc123.png")
                self.assertNotIn("image_id", i2m)
                self.assertNotIn("prompt_text", i2m)
                self.assertEqual(i2m["family"], exp_family)
                self.assertEqual(i2m["model_version"], exp_ver)

        # Grant failure raises immediately instead of calling tripo_image_to_model without an image key.
        seen_tools = []
        def failing_grant(url, body, headers, timeout, **kw):
            req = json.loads(body.decode("utf-8"))
            m = req.get("method")
            if m == "initialize":
                return 200, {"content-type": "application/json", "mcp-session-id": "s2"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"protocolVersion": "2025-03-26"}}).encode()
            if m == "notifications/initialized":
                return 202, {"mcp-session-id": "s2"}, b""
            if m == "tools/list":
                return 200, {"content-type": "application/json", "mcp-session-id": "s2"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"tools": tripo_tools}}).encode()
            seen_tools.append(req["params"]["name"])
            return 200, {"content-type": "application/json", "mcp-session-id": "s2"}, json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {
                "isError": True,
                "content": [{"type": "text", "text": json.dumps({"error": {"code": "quota_exceeded", "message": "Upload limit reached"}})}],
            }}).encode()

        binding_fail = type("B", (), {
            "connection_id": "c-tripo-fail", "mode": "tripo_mcp", "service": "tripo_api",
            "model_ids": frozenset(m["id"] for m in SPECS["tripo_mcp"]["models"]), "_tokens": tokens,
        })()
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "ref.png"
            ref.write_bytes(png_bytes)
            with self.assertRaises(mcp_client.McpError) as ctx:
                mcp_media.generate(
                    binding_fail, "3D", "P2-20260801", "", {"texture": True}, [{"path": str(ref)}],
                    Path(tmp), lambda _e: None, threading.Event(),
                    transport=lambda u, **kw: glb_bytes, mcp_transport=failing_grant, poll_interval=0.01,
                )
            self.assertIn("Upload limit reached", str(ctx.exception))
            self.assertEqual(seen_tools, ["tripo_create_image_upload_grant"])


if __name__ == "__main__":
    unittest.main()
