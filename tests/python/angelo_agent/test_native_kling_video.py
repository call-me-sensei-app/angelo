# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Kling 4.5 Preview across direct Kling AI API, official Kling MCP, fal, and Higgsfield."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.
from host_waits import CAP_S  # noqa: E402

import base64
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import (  # noqa: E402
    connection_form,
    fal_models,
    fal_queue,
    fal_video,
    flow_prices,
    generative,
    higgsfield_models,
    kling_models,
    kling_video,
    mcp_media,
    mcp_media_args,
    mcp_oauth,
    media_disclosure,
    model_catalog_feed,
    model_routes,
    provider_registry,
    studio_http,
    studio_video_ui,
    team_endpoints,
    video_resume,
)
from angelo_agent.api_connections import check_connection, probe_request  # noqa: E402
from angelo_agent.generative import GenerationBinding  # noqa: E402
from angelo_agent.provider_registry import GENAI, MCP_MODES, SPECS, TEAM_MODES, is_mcp, mcp_mode, service_mode  # noqa: E402
from angelo_agent.studio_generation import StopSignal, StudioJobs  # noqa: E402
from angelo_agent.studio_http import GatewayRejection, GenerationCancelled, GenerationError  # noqa: E402
from angelo_agent.studio_state import StudioLibrary, StudioValueError, job_provider  # noqa: E402
from angelo_agent.team_errors import TeamError  # noqa: E402

KEY = "kling-fixture-bearer-key-0123456789abcdef"
BASE = kling_models.BASE_URL
TEAM_BASE = "https://gateway.angelo.test/v1/kling"
T2V_URL = BASE + "/text-to-video/kling-4.5-preview"
I2V_URL = BASE + "/image-to-video/kling-4.5-preview"
TASK = "202612229876543210"
TASK_URL = f"{BASE}/tasks?task_ids={TASK}"
VIDEO_URL = "https://p2-kling.klingai.com/outputs/kling45-out.mp4?sig=abc"
MP4 = b"\0\0\0\x20ftypisom" + b"\0" * 64
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+axtoAAAAASUVORK5CYII=")
JPG = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xd9"
WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00" + b"\x00" * 10
OPTIONS = {"duration": 5, "resolution": "1080p", "aspect": "16:9", "audio": False}


def personal_binding(models=None):
    ids = tuple(kling_models.MODELS) if models is None else tuple(models)
    return GenerationBinding("k1", "kling_api", ids, False, KEY)


class _FakeTokens:
    def __init__(self, tokens=("tok-kling-1", "tok-kling-2")):
        self.tokens = list(tokens)
        self.calls = []

    def access_token(self, stale="", owner=None):
        self.calls.append((stale, owner))
        if stale and len(self.tokens) > 1:
            self.tokens.pop(0)
        return self.tokens[0]

    def redact(self, text):
        for tok in self.tokens:
            text = text.replace(tok, "[REDACTED]")
        return text


def team_binding(tokens=None):
    return GenerationBinding("k-team", "kling_team", tuple(kling_models.MODELS), True, "", TEAM_BASE,
                             tokens or _FakeTokens(), "org:user")


class FakeKling:
    """Fake Kling AI Singapore API + output CDN."""

    def __init__(self, statuses=("submitted", "processing", "succeeded"), *, base=BASE, task=TASK,
                 create_error=None, poll_error=None, fail_message=None, failing_reads=0,
                 read_status=None, video_status=None, video=MP4, gateway_rejects=()):
        self.base, self.task = base, task
        self.statuses = list(statuses)
        self.create_error, self.poll_error, self.fail_message = create_error, poll_error, fail_message
        self.failing_reads, self.read_status, self.video_status, self.video = failing_reads, read_status, video_status, video
        self.gateway_rejects = list(gateway_rejects)
        self.calls, self.bodies = [], []

    def __call__(self, url, body=None, headers=None, service=False, method=None, accept=(200, 201), limit=None,
                 timeout=None):
        verb = method or ("POST" if body is not None else "GET")
        hdrs = dict(headers or {})
        self.calls.append({"verb": verb, "url": url, "headers": hdrs, "service": service})
        if self.gateway_rejects and url.startswith(self.base) and self.gateway_rejects[0][0] == verb:
            _v, code, retry_after = self.gateway_rejects.pop(0)
            raise GatewayRejection(TeamError(f"gateway {code}", code=code,
                                             status=401 if code == "UNAUTHENTICATED" else 429,
                                             retry_after=retry_after))
        if verb == "POST" and url in {f"{self.base}/text-to-video/kling-4.5-preview",
                                      f"{self.base}/image-to-video/kling-4.5-preview"}:
            self.bodies.append(json.loads(body))
            if self.create_error is not None:
                return json.dumps(self.create_error).encode()
            return json.dumps({
                "code": 0, "message": "SUCCEED", "request_id": "req-create-1",
                "data": {"id": self.task, "status": "submitted"} if self.task else {},
            }).encode()
        if verb == "GET" and url == f"{self.base}/tasks?task_ids={self.task}":
            if self.read_status is not None:
                err = GenerationError("Kling AI rejected the request; not retried")
                err.status = self.read_status
                raise err
            if self.failing_reads:
                self.failing_reads -= 1
                raise GenerationError("Kling AI returned a server error (HTTP 503); not retried")
            if self.poll_error is not None:
                return json.dumps(self.poll_error).encode()
            state = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            if state == "missing":
                return json.dumps({"code": 0, "message": "SUCCEED", "data": []}).encode()
            entry = {"id": self.task, "status": state, "message": self.fail_message or ""}
            if state == "succeeded":
                entry["outputs"] = [{"type": "video", "id": "vid-1", "url": VIDEO_URL, "duration": "5"}]
            return json.dumps({"code": 0, "message": "SUCCEED", "data": [entry]}).encode()
        if url == VIDEO_URL:
            if self.video_status is not None:
                err = GenerationError("Download rejected")
                err.status = self.video_status
                raise err
            return self.video
        raise AssertionError(f"Unexpected request: {verb} {url}")


class KlingModelAndRouteTests(unittest.TestCase):
    def test_registry_and_hosts_for_direct_team_and_mcp(self):
        spec = SPECS["kling_api"]
        self.assertEqual((spec["group"], spec["provider"], spec["kind"], spec["method"]),
                         (GENAI, "KLING", "VIDEO", "API_KEY"))
        self.assertEqual(spec["base_url"], "https://api-singapore.klingai.com")
        self.assertIsNone(spec["probe"])
        self.assertEqual(spec["key_url"], "https://kling.ai/dev/api-key")
        self.assertIn("api-singapore.klingai.com", studio_http.SERVICE_HOSTS)
        self.assertIn("kling_team", TEAM_MODES)
        self.assertEqual((service_mode("kling_team"), SPECS["kling_team"]["gateway_path"]), ("kling_api", "/v1/kling"))
        self.assertEqual(team_endpoints.PROVIDER_NAMES["kling"], "Kling AI")
        self.assertIn("kling_mcp", MCP_MODES)
        self.assertTrue(is_mcp("kling_mcp"))
        self.assertEqual(mcp_mode("kling_api"), "kling_mcp")
        self.assertEqual(SPECS["kling_mcp"]["mcp_url"], "https://kling.ai/mcp")
        self.assertEqual(SPECS["kling_mcp"]["mcp_hosts"], ("kling.ai",))
        self.assertIn(("VIDEO", "kling_api"), generative.ROUTES)
        self.assertIn("kling_api", model_catalog_feed.SUPPORTED_PROVIDERS)
        self.assertIsNone(probe_request("kling_api", KEY))
        result = check_connection("kling_api", KEY)
        self.assertEqual((result.state, result.verified), ("configured", False))
        self.assertIn("Kling", connection_form.key_placeholder("kling_api"))
        self.assertIn("AK/SK", connection_form.key_hint("kling_api"))

    def test_direct_request_bodies_and_validations(self):
        route, body = kling_models.request("kling-4.5-preview", "A raven soars over snow", OPTIONS)
        self.assertEqual(route, "/text-to-video/kling-4.5-preview")
        self.assertEqual(body, {
            "prompt": "A raven soars over snow",
            "settings": {"duration": 5, "resolution": "1080p", "aspect_ratio": "16:9"},
            "options": {"watermark_info": {"enabled": False}},
        })
        route_i, body_i = kling_models.request(
            "kling-4.5-preview", "Smooth camera push from @image_1 to @image_2",
            {"duration": 15, "resolution": "480p", "aspect": "9:16"},
            first="RAWB64FIRST", last="RAWB64LAST",
        )
        self.assertEqual(route_i, "/image-to-video/kling-4.5-preview")
        self.assertNotIn("aspect_ratio", body_i["settings"])
        self.assertEqual(body_i["settings"], {"duration": 15, "resolution": "480p"})
        self.assertEqual(body_i["contents"], [
            {"type": "prompt", "text": "Smooth camera push from @image_1 to @image_2"},
            {"type": "first_frame", "url": "RAWB64FIRST", "id": "image_1"},
            {"type": "last_frame", "url": "RAWB64LAST", "id": "image_2"},
        ])
        for bad_kwargs in (
            {"prompt": "", "options": OPTIONS},
            {"prompt": "", "options": OPTIONS, "first": "RAW"},
            {"prompt": "x", "options": {"duration": 2, "resolution": "480p"}},
            {"prompt": "x", "options": {"duration": 46, "resolution": "1080p"}},
            {"prompt": "x", "options": {"duration": 5, "resolution": "720p"}},
            {"prompt": "x", "options": OPTIONS, "references": ["https://example.com/a.png"]},
            {"prompt": "x", "options": OPTIONS, "videos": ["https://example.com/a.mp4"]},
        ):
            with self.subTest(bad_kwargs=bad_kwargs), self.assertRaises(StudioValueError):
                kling_models.request("kling-4.5-preview", **bad_kwargs)

    def test_fal_and_higgsfield_kling_45_specs_and_prices(self):
        ep_t, body_t = fal_models.request("kling-v4.5-preview", "Storm over cliffs", {"duration": 45, "resolution": "480p"})
        self.assertEqual(ep_t, "kling/v4.5-preview/text-to-video")
        self.assertEqual(fal_models.app_of(ep_t), "kling/v4.5-preview")
        self.assertEqual(body_t, {"prompt": "Storm over cliffs", "duration": 45, "resolution": "480p", "aspect_ratio": "16:9"})
        # fal I2V: prompt optional with start frame alone, required with end frame.
        ep_i, body_i = fal_models.request("kling-v4.5-preview", "", {"duration": 5, "resolution": "1080p"},
                                          first="https://v3b.fal.media/a.png")
        self.assertEqual(ep_i, "kling/v4.5-preview/image-to-video")
        self.assertEqual(body_i, {"duration": 5, "resolution": "1080p", "start_image_url": "https://v3b.fal.media/a.png"})
        with self.assertRaises(StudioValueError):
            fal_models.request("kling-v4.5-preview", "", {"duration": 5},
                               first="https://v3b.fal.media/a.png", last="https://v3b.fal.media/b.png")
        _, body_fl = fal_models.request("kling-v4.5-preview", "Morph @image_1 to @image_2", {"duration": 10, "resolution": "1080p"},
                                        first="https://v3b.fal.media/a.png", last="https://v3b.fal.media/b.png")
        self.assertEqual(body_fl["end_image_url"], "https://v3b.fal.media/b.png")
        handle = fal_queue.checked_handle(ep_t, {
            "request_id": "019a1b2c-3d4e-7f80-9a1b-2c3d4e5f6a7b",
            "status_url": "https://queue.fal.run/kling/v4.5-preview/requests/019a1b2c-3d4e-7f80-9a1b-2c3d4e5f6a7b/status",
            "response_url": "https://queue.fal.run/kling/v4.5-preview/requests/019a1b2c-3d4e-7f80-9a1b-2c3d4e5f6a7b",
            "cancel_url": "https://queue.fal.run/kling/v4.5-preview/requests/019a1b2c-3d4e-7f80-9a1b-2c3d4e5f6a7b/cancel",
        })
        self.assertEqual(handle.endpoint, ep_t)

        hf_t, hf_bt = higgsfield_models.request_video("hf-kling-4.5-preview", "A kayak glides", {"duration": 5, "resolution": "480p"})
        self.assertEqual(hf_t, "kling-video/v4.5-preview/text-to-video")
        self.assertEqual(hf_bt, {"duration": 5, "prompt": "A kayak glides", "resolution": "480p", "aspect_ratio": "16:9"})
        hf_i, hf_bi = higgsfield_models.request_video(
            "hf-kling-4.5-preview", "", {"duration": 10, "resolution": "1080p"},
            first="https://cdn.higgsfield.ai/a.jpg", last="https://cdn.higgsfield.ai/b.jpg",
        )
        self.assertEqual(hf_i, "kling-video/v4.5-preview/image-to-video")
        self.assertEqual(hf_bi, {
            "duration": 10, "resolution": "1080p",
            "image_url": "https://cdn.higgsfield.ai/a.jpg", "end_image_url": "https://cdn.higgsfield.ai/b.jpg",
        })

        self.assertAlmostEqual(flow_prices.estimate("kling_api", "kling-4.5-preview", {"duration": 5, "resolution": "480p"}), 0.33, places=4)
        self.assertAlmostEqual(flow_prices.estimate("kling_api", "kling-4.5-preview", {"duration": 5, "resolution": "1080p"}), 1.23, places=4)
        self.assertAlmostEqual(flow_prices.estimate("fal_api", "kling-v4.5-preview", {"duration": 5, "resolution": "480p"}), 0.33, places=4)
        self.assertAlmostEqual(flow_prices.estimate("fal_api", "kling-v4.5-preview", {"duration": 5, "resolution": "1080p"}), 1.23, places=4)
        self.assertAlmostEqual(flow_prices.estimate("higgsfield_api", "hf-kling-4.5-preview", {"duration": 5, "resolution": "480p"}), 0.245, places=4)
        self.assertAlmostEqual(flow_prices.estimate("higgsfield_api", "hf-kling-4.5-preview", {"duration": 5, "resolution": "1080p"}), 0.985, places=4)

    def test_canonical_route_portability_and_disclosures(self):
        self.assertEqual(model_routes.canonical_id("kling_api", "kling-4.5-preview"), "kling/4.5-preview")
        self.assertEqual(model_routes.canonical_id("fal_api", "kling-v4.5-preview"), "kling/4.5-preview")
        self.assertEqual(model_routes.canonical_id("higgsfield_api", "hf-kling-4.5-preview"), "kling/4.5-preview")
        self.assertEqual(model_routes.resolve_portable_model("fal_api", "kling/4.5-preview", options={"duration": 10, "resolution": "1080p"}),
                         "kling-v4.5-preview")
        self.assertEqual(model_routes.resolve_portable_model("higgsfield_api", "kling-4.5-preview", source_mode="kling_api",
                                                             options={"duration": 5, "resolution": "480p"}, frames=2),
                         "hf-kling-4.5-preview")
        self.assertEqual(model_routes.resolve_portable_model("kling_team", "kling-v4.5-preview", source_mode="fal_api",
                                                             options={"duration": 20, "resolution": "480p"}),
                         "kling-4.5-preview")
        self.assertIn("No cancel after start", model_routes.capability_notes("kling_api", "kling-4.5-preview"))
        lines = " ".join(s for s, _ in media_disclosure.lines("kling_api", "VIDEO", False, 1))
        self.assertIn("Billed to this Kling AI account by Kling AI", lines)
        self.assertIn("Sends 1 image to Kling AI inside the request", lines)
        self.assertIn("Stop can't cancel a video Kling AI has started", lines)
        self.assertIn("Kling AI", studio_video_ui.INLINE_KLING)


class KlingDirectWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_t2v_and_i2v_raw_base64_and_webp_refusal(self):
        fake = FakeKling()
        events = []
        result = kling_video.generate(
            personal_binding(), "kling-4.5-preview", "City rain at dusk", OPTIONS, {},
            self.root, events.append, StopSignal(), transport=fake, poll_interval=0,
        )
        self.assertEqual(result["status"], "ready")
        self.assertEqual((self.root / "video.mp4").read_bytes(), MP4)
        self.assertEqual(fake.calls[0]["url"], T2V_URL)
        self.assertEqual(fake.calls[0]["headers"]["Authorization"], "Bearer " + KEY)
        self.assertEqual(fake.calls[1]["url"], TASK_URL)
        self.assertFalse(fake.calls[-1]["service"])
        self.assertTrue(any(e.get("kling_task") == TASK for e in events))

        # Local PNG + JPEG frames must send RAW Base64 without any data: prefix.
        png_path, jpg_path, webp_path = self.root / "f1.png", self.root / "f2.jpg", self.root / "bad.webp"
        png_path.write_bytes(PNG)
        jpg_path.write_bytes(JPG)
        webp_path.write_bytes(WEBP)
        fake_i2v = FakeKling()
        out_dir = self.root / "out_i2v"
        out_dir.mkdir()
        kling_video.generate(
            personal_binding(), "kling-4.5-preview", "Move from @image_1 to @image_2", OPTIONS,
            {"first": {"path": str(png_path)}, "last": {"path": str(jpg_path)}},
            out_dir, lambda _e: None, StopSignal(), transport=fake_i2v, poll_interval=0,
        )
        self.assertEqual(fake_i2v.calls[0]["url"], I2V_URL)
        contents = fake_i2v.bodies[0]["contents"]
        self.assertEqual(contents[1]["url"], base64.b64encode(PNG).decode("ascii"))
        self.assertFalse(contents[1]["url"].startswith("data:"))
        self.assertEqual(contents[2]["url"], base64.b64encode(JPG).decode("ascii"))

        # WebP frame is refused before any HTTP request is made.
        fake_webp = FakeKling()
        with self.assertRaisesRegex(GenerationError, "PNG and JPEG"):
            kling_video.generate(
                personal_binding(), "kling-4.5-preview", "Animate", OPTIONS,
                {"first": {"path": str(webp_path)}}, self.root, lambda _e: None, StopSignal(),
                transport=fake_webp, poll_interval=0,
            )
        self.assertEqual(fake_webp.calls, [])

    def test_service_error_redaction_stop_finishing_and_resume(self):
        fake_err = FakeKling(create_error={"code": 1102, "message": f"Key {KEY} resource pack exhausted"})
        with self.assertRaises(GenerationError) as ctx:
            kling_video.generate(
                personal_binding(), "kling-4.5-preview", "Prompt", OPTIONS, {},
                self.root, lambda _e: None, StopSignal(), transport=fake_err, poll_interval=0,
            )
        self.assertNotIn(KEY, str(ctx.exception))

        # Stop sets finishing and still saves the paid video.
        sig = StopSignal()
        sig.remote = True
        sig.set()
        events = []
        fake_stop = FakeKling(statuses=("processing", "succeeded"))
        stop_dir = self.root / "stop_out"
        stop_dir.mkdir()
        kling_video.follow(personal_binding(), TASK, stop_dir, events.append, sig, transport=fake_stop, poll_interval=0)
        self.assertTrue(any(e.get("status") == "finishing" for e in events))
        self.assertEqual((stop_dir / "video.mp4").read_bytes(), MP4)

        # Closing raises MonitoringPaused; video_resume resumes via saved kling_task without re-submitting.
        close_sig = StopSignal()
        close_sig.closing = True
        close_sig.set()
        with self.assertRaises(fal_video.MonitoringPaused):
            kling_video.follow(personal_binding(), TASK, stop_dir, lambda _e: None, close_sig,
                               transport=FakeKling(statuses=("processing",)), poll_interval=0)

        lib = StudioLibrary(self.root / "lib")
        asset = lib.add("VIDEO", "Shot", "Kling 4.5 Preview", "k1", status="generating",
                        mode="kling_api", model_id="kling-4.5-preview")
        asset["kling_task"] = TASK
        lib.update(asset)
        self.assertEqual(job_provider(asset), "Kling AI")
        self.assertIn("Kling AI console", video_resume._notice(asset, video_resume.SUBMIT_LOST))
        fake_resume = FakeKling(statuses=("succeeded",))
        jobs = StudioJobs(lib, fake_resume)
        video_resume._next_resume.clear()
        with patch.object(fal_video, "POLL_SECONDS", 0):
            self.assertTrue(video_resume.tick(lib, jobs, lambda _cid: personal_binding(), lambda *a: False))
            deadline = time.monotonic() + CAP_S
            while asset["id"] in jobs.active and time.monotonic() < deadline:
                jobs.pump()
                time.sleep(0.01)
            jobs.pump()
        self.assertEqual(lib.assets[asset["id"]]["status"], "ready")
        self.assertEqual([c["verb"] for c in fake_resume.calls], ["GET", "GET"])

        # A saved Kling task never resumes on another provider's connection.
        wrong = lib.add("VIDEO", "Shot 2", "Kling 4.5 Preview", "k1", status="queued",
                        mode="kling_api", model_id="kling-4.5-preview")
        lib.update(dict(wrong, kling_task=TASK))
        video_resume._next_resume.clear()
        fake_never = FakeKling()
        fal_bind = GenerationBinding("k1", "fal_api", ("kling-v4.5-preview",), True, "fal-key")
        video_resume.tick(lib, StudioJobs(lib, fake_never), lambda _cid: fal_bind, lambda *a: False)
        self.assertEqual(fake_never.calls, [])
        self.assertEqual(lib.assets[wrong["id"]]["error"], video_resume.KLING[video_resume.RECONNECT])

    def test_team_gateway_token_renewal(self):
        tokens = _FakeTokens()
        fake = FakeKling(base=TEAM_BASE, gateway_rejects=[("POST", "UNAUTHENTICATED", None)])
        out = self.root / "team_out"
        out.mkdir()
        kling_video.generate(
            team_binding(tokens), "kling-4.5-preview", "Team clip", OPTIONS, {},
            out, lambda _e: None, StopSignal(), transport=fake, poll_interval=0,
        )
        self.assertEqual(fake.calls[0]["headers"]["Authorization"], "Bearer tok-kling-1")
        self.assertEqual(fake.calls[1]["headers"]["Authorization"], "Bearer tok-kling-2")
        self.assertEqual((out / "video.mp4").read_bytes(), MP4)

    def test_mismatched_task_id_or_expired_404_is_refused(self):
        self.assertIsNone(kling_video._find_task_entry({"data": [{"id": "other-task"}]}, TASK))
        self.assertIsNone(kling_video._find_task_entry({"data": {"id": "other-task"}}, TASK))

        def expired_transport(*_a, **_kw):
            err = GenerationError("not found")
            err.status = 404
            raise err

        with self.assertRaisesRegex(GenerationError, "30 days"):
            kling_video.follow(personal_binding(), TASK, self.root, lambda _e: None, StopSignal(),
                               transport=expired_transport, poll_interval=0)


class KlingMcpTests(unittest.TestCase):
    def test_oauth_discovery_accepts_kling_unquoted_resource_metadata_header(self):
        seen = []

        def fake_http(url, *, allowed_hosts, method="GET", body=None, headers=None, accept=(200, 201), **_kw):
            seen.append((method, url))
            if url == "https://kling.ai/mcp" and method == "POST":
                return 401, {
                    "www-authenticate": "Bearer resource_metadata=https://kling.ai/.well-known/oauth-protected-resource/mcp"
                }, b"", ""
            if url == "https://kling.ai/.well-known/oauth-protected-resource/mcp":
                return 200, {}, json.dumps({
                    "resource": "https://kling.ai/mcp",
                    "authorization_servers": ["https://kling.ai/auth"],
                    "scopes_supported": ["generation.create", "generation.read", "account.credit.read"],
                }).encode(), ""
            if url == "https://kling.ai/.well-known/oauth-authorization-server/auth":
                return 200, {}, json.dumps({
                    "issuer": "https://kling.ai/auth",
                    "authorization_endpoint": "https://kling.ai/auth/authorize",
                    "token_endpoint": "https://kling.ai/auth/token",
                    "registration_endpoint": "https://kling.ai/auth/register",
                    "code_challenge_methods_supported": ["S256"],
                    "token_endpoint_auth_methods_supported": ["none"],
                }).encode(), ""
            return 404, {}, b"", ""

        discovered = mcp_oauth.discover("https://kling.ai/mcp", frozenset({"kling.ai"}), http_call=fake_http)
        self.assertEqual(discovered["resource"], "https://kling.ai/mcp")
        self.assertEqual(discovered["scope"], "generation.create generation.read account.credit.read")
        self.assertEqual(discovered["as_meta"]["token_endpoint"], "https://kling.ai/auth/token")
        self.assertEqual(seen[1], ("GET", "https://kling.ai/.well-known/oauth-protected-resource/mcp"))

    def test_kling_mcp_tool_routing_and_generation(self):
        tools = [
            {
                "name": "text_to_video",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "model": {"type": "string"},
                        "prompt": {"type": "string"},
                        "duration": {"type": "integer"},
                        "resolution": {"type": "string"},
                        "aspect_ratio": {"type": "string"},
                    },
                },
            },
            {
                "name": "image_to_video",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "model": {"type": "string"},
                        "prompt": {"type": "string"},
                        "first_frame": {"type": "string"},
                        "last_frame": {"type": "string"},
                        "duration": {"type": "integer"},
                        "resolution": {"type": "string"},
                    },
                },
            },
            {
                "name": "get_task",
                "inputSchema": {
                    "type": "object",
                    "properties": {"task_id": {"type": "string"}},
                },
            },
        ]
        self.assertEqual(mcp_media_args.role_for("kling_api", "VIDEO", "kling-4.5-preview", False), "text_video")
        self.assertEqual(mcp_media_args.role_for("kling_api", "VIDEO", "kling-4.5-preview", True), "image_video")
        self.assertEqual(mcp_media_args.role_for("higgsfield_api", "VIDEO", "hf-kling-4.5-preview", False), "kling")
        self.assertEqual(mcp_media_args.select_tool(tools, "kling_api", "text_video")["name"], "text_to_video")
        self.assertEqual(mcp_media_args.select_tool(tools, "kling_api", "image_video")["name"], "image_to_video")
        self.assertEqual(mcp_media_args.select_tool(tools, "kling_api", "status")["name"], "get_task")

        rpc_calls = []

        def fake_mcp_transport(url, raw_body, headers, **_kw):
            req = json.loads(raw_body)
            method = req["method"]
            rpc_calls.append((method, req.get("params")))
            if method == "initialize":
                return 200, {"content-type": "application/json"}, json.dumps({
                    "jsonrpc": "2.0", "id": req["id"],
                    "result": {"protocolVersion": "2025-03-26", "serverInfo": {"name": "kling-mcp"}},
                }).encode()
            if method == "notifications/initialized":
                return 202, {}, b""
            if method == "tools/list":
                return 200, {"content-type": "application/json"}, json.dumps({
                    "jsonrpc": "2.0", "id": req["id"], "result": {"tools": tools},
                }).encode()
            if method == "tools/call":
                tname = req["params"]["name"]
                if tname == "text_to_video":
                    return 200, {"content-type": "application/json"}, json.dumps({
                        "jsonrpc": "2.0", "id": req["id"],
                        "result": {"content": [{"type": "text", "text": json.dumps({"task_id": TASK, "status": "submitted"})}]},
                    }).encode()
                if tname == "get_task":
                    return 200, {"content-type": "application/json"}, json.dumps({
                        "jsonrpc": "2.0", "id": req["id"],
                        "result": {"content": [{"type": "text", "text": json.dumps({"task_id": TASK, "status": "succeeded", "video_url": VIDEO_URL})}]},
                    }).encode()
            raise AssertionError(f"Unexpected MCP RPC: {req}")

        binding = GenerationBinding(
            "k-mcp", "kling_mcp", ("kling-4.5-preview",), True, "", "https://kling.ai/mcp",
            _FakeTokens(), "mcp-scope", mcp=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            events = []
            with patch("angelo_agent.connection_access.personal_refusal_now", return_value=None):
                res = mcp_media.generate(
                    binding, "VIDEO", "kling-4.5-preview", "Lighthouse at dusk", OPTIONS, {},
                    out_dir, events.append, StopSignal(),
                    transport=lambda url, **_kw: MP4 if url == VIDEO_URL else b"",
                    mcp_transport=fake_mcp_transport, poll_interval=0,
                )
            self.assertEqual(res["status"], "ready")
            self.assertEqual((out_dir / "video.mp4").read_bytes(), MP4)
            t2v_call = next(p for m, p in rpc_calls if m == "tools/call" and p["name"] == "text_to_video")
            self.assertEqual(t2v_call["arguments"], {
                "model": "kling-4.5-preview", "prompt": "Lighthouse at dusk",
                "duration": 5, "resolution": "1080p", "aspect_ratio": "16:9",
            })


if __name__ == "__main__":
    unittest.main()
