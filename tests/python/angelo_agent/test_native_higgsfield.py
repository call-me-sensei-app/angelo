# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Higgsfield video & Soul image models: capability tables, Soul ID validation, Genjutsu Motion Transfer,
async queue lifecycle, Key auth pinning, Idempotency-Key, NSFW/failure sanitization, safe Stop vs closing,
body caps, and immediate resume reads."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import machine_clock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import fal_video, higgsfield_media, higgsfield_models, provider_registry  # noqa: E402
from angelo_agent.generative import GenerationBinding  # noqa: E402
from angelo_agent.refusal_codes import refusal_code  # noqa: E402
from angelo_agent.studio_generation import StopSignal  # noqa: E402
from angelo_agent.studio_http import GatewayRejection, GenerationCancelled, GenerationError  # noqa: E402
from angelo_agent.studio_state import StudioValueError  # noqa: E402
from angelo_agent.team_errors import TeamError  # noqa: E402

KEY_ID = "hfkeyid_12345678"
KEY_SECRET = "hfsecret_abcdef0123456789"
KEY = f"{KEY_ID}:{KEY_SECRET}"
BASE = higgsfield_models.BASE_URL
TEAM_BASE = "https://gateway.angelo.test/v1/higgsfield"
REQ_ID = "hf_req_20261210_abc123"
STATUS_URL = f"{BASE}/requests/{REQ_ID}/status"
CANCEL_URL = f"{BASE}/requests/{REQ_ID}/cancel"
CDN_VIDEO = "https://cdn.higgsfield.ai/outputs/video-1.mp4?sig=abc"
CDN_PNG = "https://cdn.higgsfield.ai/outputs/soul-1.png?sig=abc"
CDN_JPG = "https://cdn.higgsfield.ai/outputs/soul-2.jpg?sig=def"
CDN_WEBP = "https://cdn.higgsfield.ai/outputs/soul-3.webp?sig=ghi"
MP4 = b"\0\0\0\x20ftypisom" + b"\0" * 64
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+axtoAAAAASUVORK5CYII=")
# Minimal valid 1x1 JPEG (SOI + SOF0 with 1x1 dims + EOI) and 1x1 VP8X WebP for validated_image().
JPG = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xd9"
WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00" + b"\x00" * 10
VIDEO_OPTS = {"duration": 5, "resolution": "720p", "aspect": "16:9", "audio": False}
IMAGE_OPTS = {"aspect": "1:1", "resolution": "1080p"}


class _HiggsfieldBinding(GenerationBinding):
    """Test binding matching the higgsfield_api provider_specs shape (works before or after registry integration)."""

    def url(self, route):
        return (self.base_url or BASE) + route

    def request_headers(self, stale=None):
        if self.team:
            return super().request_headers(stale)
        return {"Authorization": "Key " + self._credential}


def personal_binding(models=None):
    all_ids = tuple(higgsfield_models.all_models()) if models is None else tuple(models)
    return _HiggsfieldBinding("hf1", "higgsfield_api", all_ids, True, KEY, BASE)


class _FakeTokens:
    def __init__(self, tokens=("tok-1", "tok-2")):
        self.tokens = list(tokens)
        self.calls = []

    def access_token(self, stale="", owner=""):
        self.calls.append((stale, owner))
        if stale and len(self.tokens) > 1:
            self.tokens.pop(0)
        return self.tokens[0]

    def redact(self, text):
        for tok in self.tokens:
            text = text.replace(tok, "[REDACTED]")
        return text


def team_binding(tokens=None):
    all_ids = tuple(higgsfield_models.all_models())
    return _HiggsfieldBinding("hf-team", "higgsfield_team", all_ids, True, "", TEAM_BASE,
                              tokens or _FakeTokens(), "org:user")


class FakeHiggsfield:
    """Fake Higgsfield queue API + separate CDN host."""

    def __init__(self, statuses=("queued", "in_progress", "completed"), *, base=BASE, req_id=REQ_ID,
                 output=None, media=None, error=None, submit_error=None, failing_reads=0,
                 read_status=None, media_status=None, gateway_rejects=()):
        self.base, self.req_id = base, req_id
        self.statuses = list(statuses)
        self.output = output if output is not None else {"video": {"url": CDN_VIDEO}}
        self.media = dict(media) if media is not None else {CDN_VIDEO: MP4, CDN_PNG: PNG, CDN_JPG: JPG, CDN_WEBP: WEBP}
        self.error, self.submit_error = error, submit_error
        self.failing_reads, self.read_status, self.media_status = failing_reads, read_status, media_status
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
        status_url = f"{self.base}/requests/{self.req_id}/status"
        cancel_url = f"{self.base}/requests/{self.req_id}/cancel"
        if url == cancel_url and verb == "POST":
            if self.statuses and self.statuses[0].lower() == "queued":
                self.statuses = ["canceled"]
                return json.dumps({"status": "canceled"}).encode()
            err = GenerationError("Higgsfield rejected the request (HTTP 409); not retried")
            err.status = 409
            raise err
        if url == status_url and verb == "GET":
            if self.read_status:
                err = GenerationError("Higgsfield rejected the request; not retried")
                err.status = self.read_status
                raise err
            if self.failing_reads:
                self.failing_reads -= 1
                err = GenerationError("Higgsfield returned a server error (HTTP 503); not retried")
                err.status = 503
                raise err
            state = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            answer = {"request_id": self.req_id, "status": state}
            if state.lower() == "completed":
                answer.update(self.output)
            if state.lower() in {"failed", "nsfw"} and self.error:
                answer.update(self.error)
            return json.dumps(answer).encode()
        upload_url = f"{self.base}/files/generate-upload-url"
        if url == upload_url and verb == "POST":
            ct = json.loads(body).get("content_type", "image/png")
            ext = "mp4" if ct == "video/mp4" else "png"
            return json.dumps({
                "upload_url": f"https://storage.higgsfield.example/put/up.{ext}",
                "public_url": f"https://cdn.higgsfield.example/input/up.{ext}",
                "content_type": ct,
                "upload_headers": {"Content-Type": ct, "x-amz-tagging": "retention=temporary"},
            }).encode()
        if url.startswith("https://storage.higgsfield.example/put/") and verb == "PUT":
            return b""
        if url.startswith(self.base + "/") and verb == "POST":
            self.bodies.append(json.loads(body))
            if self.submit_error:
                return json.dumps(self.submit_error).encode()
            # Intentionally return off-host status_url / cancel_url to verify they are NEVER followed.
            payload = {"status": "queued", "status_url": "https://evil.example/steal/status",
                       "cancel_url": "https://evil.example/steal/cancel"}
            if self.req_id:
                payload["request_id"] = self.req_id
            return json.dumps(payload).encode()
        if url in self.media:
            if self.media_status:
                err = GenerationError(f"The download host rejected the request (HTTP {self.media_status})")
                err.status = self.media_status
                raise err
            return self.media[url]
        raise AssertionError(f"unexpected request {verb} {url}")

    def submits(self):
        return [c for c in self.calls if c["verb"] == "POST"
                and not c["url"].endswith("/cancel") and not c["url"].endswith("/files/generate-upload-url")]

    def cancels(self):
        return [c for c in self.calls if c["verb"] == "POST" and c["url"].endswith("/cancel")]


class ModelTableAndRequestTests(unittest.TestCase):
    def test_model_catalog_helpers(self):
        self.assertEqual(higgsfield_models.DEFAULT_VIDEO_MODEL, "hf-happy-wan")
        self.assertEqual(higgsfield_models.DEFAULT_IMAGE_MODEL, "hf-soul-2")
        for mid in ("hf-happy-wan", "hf-happy-wan-prime", "hf-kling-4.5-preview", "hf-genjutsu-motion", "hf-dop-turbo"):
            self.assertTrue(higgsfield_models.is_video_model(mid))
            self.assertFalse(higgsfield_models.is_image_model(mid))
        for mid in ("hf-soul-2", "hf-soul-cinema"):
            self.assertTrue(higgsfield_models.is_image_model(mid))
            self.assertFalse(higgsfield_models.is_video_model(mid))
        self.assertEqual(set(higgsfield_models.all_models()),
                         {"hf-happy-wan", "hf-happy-wan-prime", "hf-kling-4.5-preview",
                          "hf-genjutsu-motion", "hf-dop-turbo", "hf-soul-2", "hf-soul-cinema"})

    def test_kling_45_preview_text_and_image_modes(self):
        ep, body = higgsfield_models.request_video(
            "hf-kling-4.5-preview", "A neon street", {"duration": 10, "resolution": "1080p", "aspect": "16:9"},
        )
        self.assertEqual(ep, "kling-video/v4.5-preview/text-to-video")
        self.assertEqual(body, {"prompt": "A neon street", "duration": 10, "resolution": "1080p",
                                "aspect_ratio": "16:9"})
        self.assertNotIn("generate_audio", body)

        ep, body = higgsfield_models.request_video(
            "hf-kling-4.5-preview", "Push in", {"duration": 45, "resolution": "480p", "aspect": "16:9"},
            first="https://cdn.example/f1.png", last="https://cdn.example/f2.png",
        )
        self.assertEqual(ep, "kling-video/v4.5-preview/image-to-video")
        self.assertEqual(body, {"prompt": "Push in", "duration": 45, "resolution": "480p",
                                "image_url": "https://cdn.example/f1.png",
                                "end_image_url": "https://cdn.example/f2.png"})
        self.assertNotIn("aspect_ratio", body)
        self.assertNotIn("generate_audio", body)

        for bad_kwargs in (
            dict(prompt="x", options={"duration": 2, "resolution": "1080p"}),
            dict(prompt="x", options={"duration": 46, "resolution": "1080p"}),
            dict(prompt="x", options={"duration": 5, "resolution": "720p"}),
            dict(prompt="x", options={"duration": 5, "resolution": "1080p"}, references=["https://cdn.example/r.png"]),
        ):
            with self.subTest(bad_kwargs=bad_kwargs), self.assertRaises(StudioValueError) as ctx:
                higgsfield_models.request_video("hf-kling-4.5-preview", **bad_kwargs)
            self.assertEqual(refusal_code(ctx.exception), "VALIDATION")

    def test_happy_wan_and_prime_text_image_and_reference_modes(self):
        for model, prefix in (("hf-happy-wan", "alibaba/happy-wan"),
                              ("hf-happy-wan-prime", "alibaba/happy-wan/prime")):
            ep, body = higgsfield_models.request_video(model, "A neon koi", VIDEO_OPTS)
            self.assertEqual(ep, f"{prefix}/text-to-video")
            self.assertEqual(body, {"prompt": "A neon koi", "duration": 5, "resolution": "720p",
                                    "aspect_ratio": "16:9", "generate_audio": False})

            ep, body = higgsfield_models.request_video(
                model, "Push in", {"duration": 2, "resolution": "480p", "audio": True},
                first="https://cdn.example/f1.png", last="https://cdn.example/f2.png",
            )
            self.assertEqual(ep, f"{prefix}/image-to-video")
            self.assertEqual(body, {"prompt": "Push in", "duration": 2, "resolution": "480p",
                                    "generate_audio": True, "image_url": "https://cdn.example/f1.png",
                                    "end_image_url": "https://cdn.example/f2.png"})

            refs = [f"https://cdn.example/r{i}.png" for i in range(8)]
            ep, body = higgsfield_models.request_video(
                model, "Orbit subject", {"duration": 45, "resolution": "1080p", "aspect": "21:9", "audio": True},
                references=refs, videos=["https://cdn.example/cam.mp4"],
            )
            self.assertEqual(ep, f"{prefix}/reference-to-video")
            self.assertEqual(body["image_urls"], refs)
            self.assertEqual(body["video_urls"], ["https://cdn.example/cam.mp4"])
            self.assertEqual((body["duration"], body["resolution"], body["aspect_ratio"], body["generate_audio"]),
                             (45, "1080p", "21:9", True))

        for bad_kwargs in (
            dict(prompt="", options=VIDEO_OPTS),
            dict(prompt="", options=VIDEO_OPTS, first="https://cdn.example/a.png"),
            dict(prompt="x", options={"duration": 1}),
            dict(prompt="x", options={"duration": 46}),
            dict(prompt="x", options={"duration": True}),
            dict(prompt="x", options={"resolution": "4k"}),
            dict(prompt="x", options={"aspect": "2:3"}),
            dict(prompt="x", options={"audio": "yes"}),
            dict(prompt="x", options=VIDEO_OPTS, references=["u"] * 9),
            dict(prompt="x", options=VIDEO_OPTS, videos=["v1", "v2"]),
            dict(prompt="x", options=VIDEO_OPTS, first="a", references=["r"]),
            dict(prompt="x", options=VIDEO_OPTS, last="b"),
        ):
            with self.subTest(bad_kwargs=bad_kwargs), self.assertRaises(StudioValueError) as ctx:
                higgsfield_models.request_video("hf-happy-wan", **bad_kwargs)
            self.assertEqual(refusal_code(ctx.exception), "VALIDATION")

    def test_genjutsu_motion_transfer_contract(self):
        # Valid: 1 reference video + 1..8 reference images, prompt optional, singular video_url string, NO duration (additionalProperties: false).
        ep, body = higgsfield_models.request_video(
            "hf-genjutsu-motion", "", {"duration": 10, "resolution": "1080p"},
            references=["https://cdn.example/p1.png", "https://cdn.example/p2.png"],
            videos=["https://cdn.example/motion.mp4"],
        )
        self.assertEqual(ep, "higgsfield/genjutsu/motion-transfer/v1.0")
        self.assertEqual(body, {"resolution": "1080p",
                                "image_urls": ["https://cdn.example/p1.png", "https://cdn.example/p2.png"],
                                "video_url": "https://cdn.example/motion.mp4"})
        self.assertNotIn("duration", body)
        self.assertIsInstance(body["video_url"], str)
        self.assertNotIn("video_urls", body)
        self.assertNotIn("prompt", body)
        self.assertNotIn("aspect_ratio", body)
        self.assertNotIn("generate_audio", body)

        # Prompt included when provided; 8 images accepted; duration 4..30.
        _ep, body8 = higgsfield_models.request_video(
            "hf-genjutsu-motion", "Keep studio lighting", {"duration": 30, "resolution": "480p"},
            references=[f"https://cdn.example/p{i}.png" for i in range(8)],
            videos=["https://cdn.example/motion.mp4"],
        )
        self.assertEqual(body8["prompt"], "Keep studio lighting")
        self.assertEqual(len(body8["image_urls"]), 8)

        # Refusals: missing video, missing images, text-only, frames, >8 images, >1 video, bad duration.
        for kwargs in (
            dict(prompt="dance", options={}),
            dict(prompt="dance", options={}, first="https://cdn.example/a.png"),
            dict(prompt="dance", options={}, references=["https://cdn.example/p1.png"]),
            dict(prompt="dance", options={}, videos=["https://cdn.example/m.mp4"]),
            dict(prompt="", options={}, references=["u"] * 9, videos=["v"]),
            dict(prompt="", options={}, references=["u"], videos=["v1", "v2"]),
            dict(prompt="", options={"duration": 3}, references=["u"], videos=["v"]),
            dict(prompt="", options={"duration": 31}, references=["u"], videos=["v"]),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(StudioValueError) as ctx:
                higgsfield_models.request_video("hf-genjutsu-motion", **kwargs)
            self.assertEqual(refusal_code(ctx.exception), "VALIDATION")

    def test_dop_turbo_text_and_image_modes(self):
        ep, body = higgsfield_models.request_video(
            "hf-dop-turbo", "Slow dolly shot", {"duration": 10, "resolution": "1080p", "aspect": "1:1"},
        )
        self.assertEqual(ep, "higgsfield-ai/dop/turbo")
        self.assertEqual(body, {"prompt": "Slow dolly shot", "duration": 10, "resolution": "1080p", "aspect_ratio": "1:1"})
        self.assertNotIn("generate_audio", body)

        ep, img_body = higgsfield_models.request_video(
            "hf-dop-turbo", "", {"duration": 5, "resolution": "720p"},
            first="https://cdn.example/start.png", last="https://cdn.example/end.png",
        )
        self.assertEqual(ep, "higgsfield-ai/dop/turbo")
        self.assertEqual(img_body, {"duration": 5, "resolution": "720p",
                                    "image_url": "https://cdn.example/start.png",
                                    "tail_image_url": "https://cdn.example/end.png"})

        for kwargs in (
            dict(prompt="", options={"duration": 5}),
            dict(prompt="x", options={"duration": 6}),
            dict(prompt="x", options={"resolution": "480p"}),
            dict(prompt="x", options={"aspect": "21:9"}),
            dict(prompt="x", options={"duration": 5}, references=["https://cdn.example/r.png"]),
            dict(prompt="x", options={"duration": 5}, videos=["https://cdn.example/v.mp4"]),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(StudioValueError):
                higgsfield_models.request_video("hf-dop-turbo", **kwargs)

    def test_soul_2_and_soul_cinema_with_and_without_soul_id(self):
        ep, body = higgsfield_models.request_image("hf-soul-2", "Editorial portrait", IMAGE_OPTS)
        self.assertEqual(ep, "higgsfield-ai/soul/v2/standard")
        self.assertEqual(body, {"prompt": "Editorial portrait", "aspect_ratio": "1:1", "resolution": "1080p"})
        self.assertNotIn("custom_reference_id", body)
        self.assertNotIn("soul_id", body)
        self.assertNotIn("image_urls", body)

        ep, body_soul = higgsfield_models.request_image(
            "hf-soul-2", "Same hero in Tokyo rain",
            {"aspect": "16:9", "resolution": "720p", "soul_id": "  hero_01-v2  "},
        )
        self.assertEqual(ep, "higgsfield-ai/soul/v2/standard")
        self.assertEqual(body_soul, {
            "prompt": "Same hero in Tokyo rain", "aspect_ratio": "16:9", "resolution": "720p",
            "custom_reference_id": "hero_01-v2", "custom_reference_strength": 1.0,
        })

        ep_c, body_c = higgsfield_models.request_image(
            "hf-soul-cinema", "Anamorphic still", {"soul_id": "char_cinema_9"},
        )
        self.assertEqual(ep_c, "higgsfield-ai/soul/cinema")
        self.assertEqual(body_c, {"prompt": "Anamorphic still", "aspect_ratio": "1:1",
                                  "resolution": "1080p", "custom_reference_id": "char_cinema_9",
                                  "custom_reference_strength": 1.0})

        for bad_soul in ("bad id", "soul/123", "../etc", "soul?x=1", "a" * 129, "bad$id", 12345):
            with self.subTest(bad_soul=bad_soul), self.assertRaises(StudioValueError) as ctx:
                higgsfield_models.request_image("hf-soul-2", "Portrait", {"soul_id": bad_soul})
            self.assertEqual(refusal_code(ctx.exception), "VALIDATION")

        for bad_call in (
            ("hf-soul-2", "", IMAGE_OPTS, ()),
            ("hf-soul-2", "x", {"resolution": "4K"}, ()),
            ("hf-soul-2", "x", {"aspect": "21:9"}, ()),
            ("hf-soul-2", "x", IMAGE_OPTS, ["https://cdn.example/face1.png"]),
            ("unknown-model", "x", IMAGE_OPTS, ()),
        ):
            with self.subTest(bad_call=bad_call), self.assertRaises(StudioValueError):
                higgsfield_models.request_image(*bad_call)


class MediaLifecycleTests(unittest.TestCase):
    def run_video(self, hf, model="hf-happy-wan", prompt="A fox", options=None, inputs=None, cancel=None,
                  binding=None):
        with tempfile.TemporaryDirectory() as root:
            events, signal = [], cancel or StopSignal()

            def emit(event):
                events.append(event)
                if cancel is not None and "higgsfield_request" in event:
                    signal.set()
            result = higgsfield_media.generate_video(
                binding or personal_binding(), model, prompt,
                VIDEO_OPTS if options is None else options, inputs or {},
                Path(root), emit, signal, hf, poll_interval=0,
            )
            return result, events, (Path(root) / "video.mp4").read_bytes()

    def run_image(self, hf, model="hf-soul-2", prompt="Portrait", options=None, references=(), cancel=None,
                  binding=None):
        with tempfile.TemporaryDirectory() as root:
            events, signal = [], cancel or StopSignal()

            def emit(event):
                events.append(event)
                if cancel is not None and "higgsfield_request" in event:
                    signal.set()
            result = higgsfield_media.generate_image(
                binding or personal_binding(), model, prompt,
                IMAGE_OPTS if options is None else options, references,
                Path(root), emit, signal, hf, poll_interval=0,
            )
            saved = {name: (Path(root) / name).read_bytes() for name in result["files"]}
            return result, events, saved

    def test_video_lifecycle_auth_pinning_idempotency_and_offhost_status_url_ignored(self):
        with tempfile.TemporaryDirectory() as root:
            frame = Path(root) / "frame.png"
            frame.write_bytes(PNG)
            hf = FakeHiggsfield(statuses=("QUEUED", "In_Progress", "COMPLETED"))
            result, events, video = self.run_video(hf, inputs={"first": {"path": str(frame)}})

        self.assertEqual((result["status"], result["files"], video), ("ready", ["video.mp4"], MP4))
        self.assertEqual(len(hf.submits()), 1)
        submit = hf.submits()[0]
        self.assertEqual(submit["url"], f"{BASE}/alibaba/happy-wan/image-to-video")
        self.assertTrue(submit["headers"].get("Idempotency-Key"))
        self.assertEqual(hf.bodies[0]["image_url"], "https://cdn.higgsfield.example/input/up.png")
        puts = [c for c in hf.calls if c["verb"] == "PUT"]
        self.assertEqual(len(puts), 1)
        self.assertEqual(puts[0]["headers"].get("x-amz-tagging"), "retention=temporary")
        self.assertIsNone(puts[0]["headers"].get("Authorization"))

        # higgsfield_request MUST be emitted before any polling or downloading.
        saved = next(e for e in events if "higgsfield_request" in e)
        self.assertEqual((saved["higgsfield_request"], saved["higgsfield_kind"], saved["task_id"]),
                         (REQ_ID, "VIDEO", REQ_ID))
        self.assertLess(events.index(saved), [e.get("status") for e in events].index("downloading"))

        # Auth header sent ONLY on api.higgsfield.ai, NEVER on upload storage or download CDN, and evil.example never contacted!
        for call in hf.calls:
            self.assertNotIn("evil.example", call["url"])
            if call["url"].startswith(BASE):
                self.assertEqual(call["headers"].get("Authorization"), f"Key {KEY}")
            else:
                self.assertIn(call["url"], (CDN_VIDEO, "https://storage.higgsfield.example/put/up.png"))
                self.assertIsNone(call["headers"].get("Authorization"))
                self.assertFalse(call["service"])

    def test_video_output_url_shapes_and_genjutsu_local_plus_https_inputs(self):
        for output in (
            {"video": {"url": CDN_VIDEO}},
            {"output": {"video_url": CDN_VIDEO}},
            {"videos": [{"url": CDN_VIDEO}]},
        ):
            with self.subTest(output=output):
                result, _events, video = self.run_video(FakeHiggsfield(statuses=("completed",), output=output))
                self.assertEqual((result["status"], video), ("ready", MP4))

        # Genjutsu accepts direct https:// URLs without downloading them AND inlines local MP4 / PNG files.
        with tempfile.TemporaryDirectory() as root:
            clip = Path(root) / "motion.mp4"
            clip.write_bytes(MP4)
            hf = FakeHiggsfield(statuses=("completed",))
            result, _events, _video = self.run_video(
                hf, model="hf-genjutsu-motion", prompt="", options={"duration": 6, "resolution": "720p"},
                inputs={"references": [{"url": "https://assets.example/subject.png"}],
                        "videos": [{"path": str(clip)}]},
            )
        self.assertEqual(result["status"], "ready")
        self.assertEqual(hf.bodies[0]["image_urls"], ["https://assets.example/subject.png"])
        self.assertEqual(hf.bodies[0]["video_url"], "https://cdn.higgsfield.example/input/up.mp4")
        self.assertNotIn("duration", hf.bodies[0])
        self.assertFalse(any("assets.example" in c["url"] for c in hf.calls))

        # Also accepts a direct https:// reference video URL without downloading it.
        hf_url = FakeHiggsfield(statuses=("completed",))
        self.run_video(
            hf_url, model="hf-genjutsu-motion", prompt="", options={"duration": 5, "resolution": "720p"},
            inputs={"references": [{"url": "https://assets.example/subject.png"}],
                    "videos": [{"url": "https://assets.example/motion.mp4"}]},
        )
        self.assertEqual(hf_url.bodies[0]["video_url"], "https://assets.example/motion.mp4")

    def test_image_lifecycle_png_jpeg_webp_and_output_shapes(self):
        cases = (
            ("hf-soul-2", {"images": [{"url": CDN_PNG}]}, ["image-1.png"], {"image-1.png": PNG}),
            ("hf-soul-2", {"image": {"url": CDN_JPG}}, ["image-1.jpg"], {"image-1.jpg": JPG}),
            ("hf-soul-cinema", {"output": {"image_url": CDN_WEBP}}, ["image-1.webp"], {"image-1.webp": WEBP}),
            ("hf-soul-2", {"images": [{"url": CDN_PNG}, {"url": CDN_JPG}]},
             ["image-1.png", "image-2.jpg"], {"image-1.png": PNG, "image-2.jpg": JPG}),
        )
        for model, output, expected_files, expected_bytes in cases:
            with self.subTest(model=model, output=output):
                hf = FakeHiggsfield(statuses=("queued", "in_progress", "completed"), output=output)
                result, events, saved = self.run_image(
                    hf, model=model, options={"aspect": "16:9", "resolution": "720p", "soul_id": "hero_9"},
                )
                self.assertEqual(result["status"], "ready")
                self.assertEqual(result["files"], expected_files)
                self.assertEqual(result["thumbnail"], expected_files[0])
                self.assertEqual(saved, expected_bytes)
                saved_evt = next(e for e in events if "higgsfield_request" in e)
                self.assertEqual(saved_evt["higgsfield_kind"], "IMAGE")
                self.assertEqual(hf.bodies[0]["custom_reference_id"], "hero_9")
                self.assertEqual(hf.bodies[0]["custom_reference_strength"], 1.0)
                # Download CDN never sees the API key.
                for call in hf.calls:
                    if not call["url"].startswith(BASE):
                        self.assertIsNone(call["headers"].get("Authorization"))

    def test_nsfw_and_failed_errors_sanitize_keys(self):
        with self.assertRaises(GenerationError) as nsfw_plain:
            self.run_video(FakeHiggsfield(statuses=("nsfw",)))
        self.assertIn("safety", str(nsfw_plain.exception).lower())

        with self.assertRaises(GenerationError) as nsfw_msg:
            self.run_video(FakeHiggsfield(
                statuses=("NSFW",),
                error={"message": f"blocked with {KEY} and {KEY_SECRET} and {KEY_ID}"},
            ))
        for secret in (KEY, KEY_ID, KEY_SECRET):
            self.assertNotIn(secret, str(nsfw_msg.exception))

        with self.assertRaises(GenerationError) as failed_err:
            self.run_video(FakeHiggsfield(
                statuses=("failed",),
                error={"error": {"code": "ModelError", "message": f"failed for {KEY} ({KEY_SECRET})"}},
            ))
        for secret in (KEY, KEY_ID, KEY_SECRET):
            self.assertNotIn(secret, str(failed_err.exception))

        with self.assertRaises(GenerationError) as submit_err:
            self.run_video(FakeHiggsfield(
                req_id="", submit_error={"error": {"code": "BadKey", "message": f"invalid {KEY}"}},
            ))
        for secret in (KEY, KEY_ID, KEY_SECRET):
            self.assertNotIn(secret, str(submit_err.exception))

    def test_stop_cancels_queued_but_keeps_polling_in_progress_for_billed_media(self):
        cancel_q = StopSignal()
        cancel_q.remote = True
        hf_q = FakeHiggsfield(statuses=("queued",))
        with self.assertRaises(GenerationCancelled):
            self.run_video(hf_q, cancel=cancel_q)
        self.assertEqual(len(hf_q.cancels()), 1)
        self.assertEqual(hf_q.cancels()[0]["url"], CANCEL_URL)

        # In-progress returns 409 on /cancel: cancel_request ignores 4xx, follow keeps polling and saves MP4!
        cancel_ip = StopSignal()
        cancel_ip.remote = True
        hf_ip = FakeHiggsfield(statuses=("in_progress", "completed"))
        result, _events, video = self.run_video(hf_ip, cancel=cancel_ip)
        self.assertEqual((result["status"], video), ("ready", MP4))
        self.assertEqual(len(hf_ip.cancels()), 1)

        # Same for image generation in_progress -> completed!
        cancel_img = StopSignal()
        cancel_img.remote = True
        hf_img = FakeHiggsfield(statuses=("in_progress", "completed"), output={"images": [{"url": CDN_PNG}]})
        result_img, _events_img, saved_img = self.run_image(hf_img, cancel=cancel_img)
        self.assertEqual((result_img["status"], saved_img), ("ready", {"image-1.png": PNG}))
        self.assertEqual(len(hf_img.cancels()), 1)

    def test_closing_pauses_without_cancel_and_transient_vs_terminal_reads(self):
        cancel = StopSignal()
        cancel.closing = True
        hf = FakeHiggsfield(statuses=("queued",))
        with self.assertRaises(fal_video.MonitoringPaused):
            self.run_video(hf, cancel=cancel)
        self.assertEqual(hf.cancels(), [])

        for code in (401, 403, 404):
            with self.subTest(code=code), self.assertRaises(GenerationError) as gone:
                self.run_video(FakeHiggsfield(read_status=code))
            self.assertNotIsInstance(gone.exception, fal_video.MonitoringPaused)

        with self.assertRaises(fal_video.MonitoringPaused):
            self.run_video(FakeHiggsfield(failing_reads=fal_video.STATUS_FAILURES))

        result, _events, video = self.run_video(FakeHiggsfield(failing_reads=2))
        self.assertEqual((result["status"], video), ("ready", MP4))

    def test_bad_media_bytes_expired_links_missing_id_and_body_cap(self):
        with self.assertRaises(GenerationError):
            self.run_video(FakeHiggsfield(statuses=("completed",), media={CDN_VIDEO: b"<html>nope</html>"}))
        with self.assertRaises(GenerationError):
            self.run_image(FakeHiggsfield(statuses=("completed",), output={"images": [{"url": CDN_PNG}]},
                                          media={CDN_PNG: b"not-an-image"}))
        with self.assertRaises(GenerationError) as expired:
            self.run_video(FakeHiggsfield(statuses=("completed",), media_status=403))
        self.assertNotIsInstance(expired.exception, fal_video.MonitoringPaused)
        self.assertIn(REQ_ID, str(expired.exception))

        with self.assertRaises(fal_video.MonitoringPaused):
            self.run_video(FakeHiggsfield(statuses=("completed",), media_status=503))

        with self.assertRaises(GenerationError) as no_id:
            self.run_video(FakeHiggsfield(req_id=""))
        self.assertIn("dashboard", str(no_id.exception))

        with tempfile.TemporaryDirectory() as root:
            frame = Path(root) / "frame.png"
            frame.write_bytes(PNG)
            hf = FakeHiggsfield()
            with patch.object(higgsfield_media, "MAX_BODY", 10), self.assertRaises(GenerationError) as big:
                self.run_video(hf, inputs={"first": {"path": str(frame)}})
        self.assertIn("too large", str(big.exception))
        self.assertEqual(hf.calls, [])
        self.assertLess(higgsfield_media.MAX_TEAM_BODY, 32 * 2 ** 20)

    def test_pre_submit_stop_and_refusals_send_nothing(self):
        hf = FakeHiggsfield()
        cancel = StopSignal()
        cancel.set()
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(GenerationCancelled):
                higgsfield_media.generate_video(personal_binding(), "hf-happy-wan", "A fox", VIDEO_OPTS, {},
                                                Path(root), lambda e: None, cancel, hf, poll_interval=0)
            with self.assertRaises(GenerationCancelled):
                higgsfield_media.generate_image(personal_binding(), "hf-soul-2", "Portrait", IMAGE_OPTS, (),
                                                Path(root), lambda e: None, cancel, hf, poll_interval=0)
            with self.assertRaises(GenerationError):
                higgsfield_media.generate_video(personal_binding(models=("hf-soul-2",)), "hf-happy-wan", "A fox",
                                                VIDEO_OPTS, {}, Path(root), lambda e: None, StopSignal(), hf)
            with self.assertRaises(GenerationError):
                higgsfield_media.generate_video(personal_binding(), "hf-happy-wan", "A fox", VIDEO_OPTS,
                                                {"first": {"url": "http://insecure.example/x.png"}},
                                                Path(root), lambda e: None, StopSignal(), hf)
            with self.assertRaises(StudioValueError):
                higgsfield_media.generate_image(personal_binding(), "hf-soul-2", "Portrait", IMAGE_OPTS,
                                                [{"url": "https://cdn.example/x.png"}],
                                                Path(root), lambda e: None, StopSignal(), hf)
        self.assertEqual(hf.calls, [])

    def test_follow_reads_immediately_deduplicates_events_and_validates_request_id(self):
        hf = FakeHiggsfield(statuses=("queued", "queued", "in_progress", "in_progress", "completed"))
        events = []
        started = machine_clock.start(self)
        with tempfile.TemporaryDirectory() as root:
            result = higgsfield_media.follow(personal_binding(), REQ_ID, Path(root), events.append, StopSignal(),
                                             hf, poll_interval=0, kind="VIDEO")
        self.assertEqual(result["status"], "ready")
        self.assertEqual([(e["status"], e["progress"]) for e in events],
                         [("queued", 5), ("generating", 50), ("downloading", 95)])

        hf_resume = FakeHiggsfield(statuses=("completed",))
        started = machine_clock.start(self)
        with tempfile.TemporaryDirectory() as root:
            higgsfield_media.follow(personal_binding(), REQ_ID, Path(root), lambda e: None, StopSignal(),
                                    hf_resume, poll_interval=30, kind="VIDEO")
        started.assert_within(5)

        self.assertEqual(higgsfield_media.request_id("abc_123-XYZ"), "abc_123-XYZ")
        for bad in ("", None, 123, "../etc", "a b", "a" * 161, "req/1"):
            with self.subTest(bad=bad), self.assertRaises(GenerationError):
                higgsfield_media.request_id(bad)

    def test_team_gateway_bearer_renewal_and_key_scheme_spec_compatibility(self):
        tokens = _FakeTokens(("tok-stale", "tok-fresh"))
        hf_team = FakeHiggsfield(
            base=TEAM_BASE, statuses=("completed",),
            gateway_rejects=[("POST", "UNAUTHENTICATED", None), ("GET", "RATE_LIMITED", 0)],
        )
        result, _events, video = self.run_video(hf_team, binding=team_binding(tokens))
        self.assertEqual((result["status"], video), ("ready", MP4))
        submits = hf_team.submits()
        self.assertEqual(len(submits), 2)
        self.assertEqual(submits[0]["headers"]["Authorization"], "Bearer tok-stale")
        self.assertEqual(submits[1]["headers"]["Authorization"], "Bearer tok-fresh")
        self.assertEqual(submits[0]["headers"]["Idempotency-Key"], submits[1]["headers"]["Idempotency-Key"])

        # Verify stock GenerationBinding uses "Key <KEY>" when provider_specs defines auth_scheme="Key".
        real_binding = GenerationBinding("hf1", "higgsfield_api", ("hf-happy-wan",), True, KEY)
        self.assertEqual(real_binding.request_headers(), {"Authorization": f"Key {KEY}"})
        self.assertEqual(real_binding.url("/requests/r1/status"), f"{BASE}/requests/r1/status")

    def test_three_way_happywan_route_portability_and_studio_controls(self):
        from angelo_agent import model_routes, studio_controls, studio_video_ui
        for canonical, hf_id, fal_id, ali_id in (
            ("alibaba/happy-wan", "hf-happy-wan", "happy-wan", "happywan"),
            ("alibaba/happy-wan-prime", "hf-happy-wan-prime", "happy-wan-prime", "happywan-prime"),
        ):
            self.assertEqual(model_routes.canonical_id("higgsfield_api", hf_id), canonical)
            self.assertEqual(model_routes.canonical_id("higgsfield_team", hf_id), canonical)
            self.assertEqual(model_routes.resolve_portable_model("higgsfield_api", fal_id, source_mode="fal_api"), hf_id)
            self.assertEqual(model_routes.resolve_portable_model("higgsfield_api", ali_id, source_mode="model_studio_api"), hf_id)
            self.assertEqual(model_routes.resolve_portable_model("fal_api", hf_id, source_mode="higgsfield_api"), fal_id)
        genjutsu_caps = studio_controls.capabilities("higgsfield_api", "hf-genjutsu-motion")
        self.assertIn("reference", genjutsu_caps["modes"])
        self.assertIn("720p", genjutsu_caps["usd_per_second"])
        self.assertIn("720p", studio_video_ui.rate_note("higgsfield_api", "hf-genjutsu-motion", "720p"))
        soul_caps = studio_controls.capabilities("higgsfield_api", "hf-soul-2")
        self.assertIn("soul_id", soul_caps)
        self.assertEqual(studio_controls.generation_options("higgsfield_api", "hf-soul-2", {"soul_id": "hero_01"})["soul_id"], "hero_01")


if __name__ == "__main__":
    unittest.main()
