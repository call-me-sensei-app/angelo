# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Magnific / Freepik provider tests: all 4 models, option validation, async lifecycle,
credential scoping & redaction, pause/resume with endpoint allowlist, body caps, and
stub-bpy source capture & return-path delivery."""

import suite_isolation  # noqa: F401  First: never see a real provider login (provider_isolation.py).

import ast
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    fal_video,
    magnific_media,
    magnific_models,
    magnific_ops,
)
from angelo_agent.studio_generation import StopSignal  # noqa: E402
from angelo_agent.studio_http import GatewayRejection, GenerationCancelled, GenerationError  # noqa: E402
from angelo_agent.studio_state import StudioValueError  # noqa: E402
from angelo_agent.team_errors import TeamError  # noqa: E402

KEY = "FPSX-magnific-fixture-key-0123456789abcdef"
TEAM_TOKEN = "agk_team_token_fixture_9876543210fedcba"
TEAM_TOKEN_NEXT = "agk_team_token_renewed_1122334455667788"
BASE = magnific_models.BASE_URL
TEAM_BASE = "https://gateway.angelo.example" + magnific_models.TEAM_GATEWAY_PATH
TASK = "task-magnific-20261210-abc123"
CDN_URL = "https://cdn-magnific.freepik.com/results/out.png?token=signed-cdn-only"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+axtoAAAAASUVORK5CYII="
)
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
WEBP = b"RIFF\x18\x00\x00\x00WEBPVP8L\x0c\x00\x00\x00/\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"


class FakeBinding:
    """Credential-scoped personal BYOK or team gateway binding for Magnific tests."""

    def __init__(self, *, team=False, model_ids=None, base_url=None, key=KEY, token=TEAM_TOKEN):
        self.connection_id = "mag-team" if team else "mag-personal"
        self.mode = "magnific_team" if team else "magnific_api"
        self.model_ids = tuple(magnific_models.MODELS) if model_ids is None else tuple(model_ids)
        self.verified = True
        self.team = team
        self._key = key
        self._token = token
        self.base_url = base_url or (TEAM_BASE if team else BASE)
        self.renewals = 0

    def url(self, route):
        return self.base_url + route

    def request_headers(self, stale=None):
        if self.team:
            if stale:
                self.renewals += 1
                self._token = TEAM_TOKEN_NEXT
            return {"Authorization": "Bearer " + self._token}
        return {magnific_models.AUTH_HEADER: self._key}

    def redact(self, text):
        text = str(text)
        for secret in (self._key, self._token, TEAM_TOKEN, TEAM_TOKEN_NEXT):
            if secret:
                text = text.replace(secret, "[REDACTED]")
        return text


class FakeMagnific:
    """Fake Freepik / Magnific API + CDN server recording every request and header."""

    def __init__(self, *, endpoint="/image-upscaler", base=BASE, statuses=("CREATED", "IN_PROGRESS", "COMPLETED"),
                 output_bytes=PNG, use_result_url=False, task=TASK, create_error=None, poll_error=None,
                 poll_http_status=None, download_status=None, failing_polls=0, reject_first_auth=False,
                 on_poll=None, transport_error=None, cdn_url=CDN_URL):
        self.endpoint = endpoint
        self.base = base
        self.statuses = list(statuses)
        self.output_bytes = output_bytes
        self.use_result_url = use_result_url
        self.task = task
        self.create_error = create_error
        self.poll_error = poll_error
        self.poll_http_status = poll_http_status
        self.download_status = download_status
        self.failing_polls = failing_polls
        self.reject_first_auth = reject_first_auth
        self.on_poll = on_poll
        self.transport_error = transport_error
        self.cdn_url = cdn_url
        self.calls = []
        self.bodies = []

    @property
    def create_url(self):
        return self.base + self.endpoint

    @property
    def poll_url(self):
        return f"{self.base}{self.endpoint}/{self.task}"

    def creates(self):
        return [c for c in self.calls if c["verb"] == "POST" and c["url"] == self.create_url]

    def polls(self):
        return [c for c in self.calls if c["verb"] == "GET" and c["url"] == self.poll_url]

    def __call__(self, url, body=None, headers=None, service=False, method=None, accept=(200, 201),
                 limit=None, timeout=None):
        verb = method or ("POST" if body is not None else "GET")
        hdrs = dict(headers or {})
        self.calls.append({"verb": verb, "url": url, "headers": hdrs, "service": service})
        if self.transport_error and url.startswith(self.base):
            raise GenerationError(self.transport_error)
        if url == self.create_url and verb == "POST":
            if self.reject_first_auth:
                self.reject_first_auth = False
                raise GatewayRejection(TeamError("Sign in again", code="UNAUTHENTICATED", status=401))
            self.bodies.append(json.loads(body))
            if self.create_error is not None:
                return json.dumps(self.create_error).encode("utf-8")
            payload = {"data": {"task_id": self.task, "status": "CREATED"} if self.task else {"status": "CREATED"}}
            return json.dumps(payload).encode("utf-8")
        if url == self.poll_url and verb == "GET":
            if self.on_poll:
                self.on_poll()
            if self.poll_http_status:
                err = GenerationError("Magnific rejected the request; not retried")
                err.status = self.poll_http_status
                raise err
            if self.failing_polls:
                self.failing_polls -= 1
                raise GenerationError("Magnific returned a server error (HTTP 503); not retried")
            state = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            data = {"task_id": self.task, "status": state}
            if state.upper() == "COMPLETED":
                if self.use_result_url:
                    data["result_url"] = self.cdn_url
                else:
                    data["generated"] = [self.cdn_url]
            if state.upper() == "FAILED" and self.poll_error is not None:
                if isinstance(self.poll_error, dict):
                    data.update(self.poll_error)
                else:
                    data["error"] = self.poll_error
            return json.dumps({"data": data}).encode("utf-8")
        if url == self.cdn_url and verb == "GET":
            if self.download_status:
                err = GenerationError(f"The download host rejected the request (HTTP {self.download_status})")
                err.status = self.download_status
                raise err
            return self.output_bytes
        raise AssertionError(f"Unexpected request: {verb} {url}")


class ModelSpecAndValidationTests(unittest.TestCase):
    def test_all_four_models_build_documented_request_bodies(self):
        self.assertEqual(magnific_models.DEFAULT_MODEL, "magnific-upscale-creative")
        self.assertEqual(magnific_models.SOURCES, ("VIEWPORT", "RENDER_RESULT", "MATERIAL_TEXTURE", "STUDIO_ASSET"))
        self.assertEqual(magnific_models.TARGETS, ("IMAGE_EDITOR", "MATERIAL", "COMPOSITOR", "STUDIO_LIBRARY"))
        self.assertEqual(
            magnific_models.ENDPOINTS,
            frozenset({"/image-upscaler", "/image-upscaler-precision-v2", "/image-relight", "/image-style-transfer"}),
        )

        # 1. Magnific Creative Upscaler (defaults + optional prompt)
        ep, body = magnific_models.request("magnific-upscale-creative", "Crisp studio lighting", {}, ["SRC_B64"])
        self.assertEqual(ep, "/image-upscaler")
        self.assertEqual(body, {
            "image": "SRC_B64",
            "scale_factor": "2x",
            "creativity": 0,
            "hdr": 0,
            "resemblance": 0,
            "fractality": 0,
            "optimized_for": "3d_renders",
            "prompt": "Crisp studio lighting",
        })
        ep, body_no_prompt = magnific_models.request(
            "magnific-upscale-creative", "",
            {"scale_factor": "16x", "creativity": 8, "hdr": -4, "resemblance": 10, "fractality": -10,
             "optimized_for": "films_n_photography"},
            ["SRC_B64"],
        )
        self.assertNotIn("prompt", body_no_prompt)
        self.assertEqual((body_no_prompt["scale_factor"], body_no_prompt["creativity"], body_no_prompt["hdr"],
                          body_no_prompt["resemblance"], body_no_prompt["fractality"], body_no_prompt["optimized_for"]),
                         ("16x", 8, -4, 10, -10, "films_n_photography"))

        # 2. Magnific Precision Upscaler
        ep, body = magnific_models.request("magnific-upscale-precision", "ignored prompt", {}, ["SRC_B64"])
        self.assertEqual(ep, "/image-upscaler-precision-v2")
        self.assertEqual(body, {
            "image": "SRC_B64",
            "scale_factor": 2,
            "sharpen": 7,
            "smart_grain": 7,
            "ultra_detail": 30,
            "flavor": "sublime",
        })
        ep, custom_prec = magnific_models.request(
            "magnific-upscale-precision", "",
            {"scale_factor": 16, "sharpen": 100, "smart_grain": 0, "ultra_detail": 65, "flavor": "photo_denoiser"},
            ["SRC_B64"],
        )
        self.assertEqual((custom_prec["scale_factor"], custom_prec["flavor"], custom_prec["ultra_detail"]),
                         (16, "photo_denoiser", 65))

        # 3. Magnific Relight (with prompt only, with light reference only, and with both)
        ep, relight_prompt = magnific_models.request("magnific-relight", "Golden hour rim light", {}, ["SRC_B64"])
        self.assertEqual(ep, "/image-relight")
        self.assertEqual(relight_prompt, {
            "image": "SRC_B64",
            "light_transfer_strength": 100,
            "interpolate_from_original": False,
            "change_background": True,
            "style": "standard",
            "preserve_details": True,
            "prompt": "Golden hour rim light",
        })
        self.assertNotIn("transfer_light_from_reference_image", relight_prompt)

        ep, relight_ref = magnific_models.request(
            "magnific-relight", "",
            {"light_transfer_strength": 75, "interpolate_from_original": True, "change_background": False,
             "style": "contrasted_n_hdr", "preserve_details": False},
            ["SRC_B64", "LIGHT_REF_B64"],
        )
        self.assertEqual(relight_ref["transfer_light_from_reference_image"], "LIGHT_REF_B64")
        self.assertNotIn("prompt", relight_ref)
        self.assertEqual((relight_ref["light_transfer_strength"], relight_ref["interpolate_from_original"],
                          relight_ref["change_background"], relight_ref["style"], relight_ref["preserve_details"]),
                         (75, True, False, "contrasted_n_hdr", False))

        # 4. Magnific Style Transfer (requires source + style reference)
        ep, style_body = magnific_models.request(
            "magnific-style-transfer", "Painterly brushwork",
            {"style_strength": 85, "structure_strength": 40, "is_portrait": True,
             "flavor": "futuristic", "engine": "3d_cartoon"},
            ["SRC_B64", "STYLE_REF_B64"],
        )
        self.assertEqual(ep, "/image-style-transfer")
        self.assertEqual(style_body, {
            "image": "SRC_B64",
            "reference_image": "STYLE_REF_B64",
            "style_strength": 85,
            "structure_strength": 40,
            "is_portrait": True,
            "flavor": "futuristic",
            "engine": "3d_cartoon",
            "prompt": "Painterly brushwork",
        })

    def test_validation_refusals_catch_bad_inputs_and_out_of_range_options(self):
        bad_cases = [
            ("unknown-model", "hi", {}, ["SRC"]),
            # Missing source image
            ("magnific-upscale-creative", "hi", {}, []),
            ("magnific-upscale-precision", "", {}, []),
            ("magnific-relight", "sunset", {}, []),
            ("magnific-style-transfer", "oil", {}, []),
            # Too many images
            ("magnific-upscale-creative", "", {}, ["A", "B"]),
            ("magnific-upscale-precision", "", {}, ["A", "B"]),
            ("magnific-relight", "sunset", {}, ["A", "B", "C"]),
            ("magnific-style-transfer", "", {}, ["A", "B", "C"]),
            # Relight missing both prompt and light reference
            ("magnific-relight", "", {}, ["SRC"]),
            ("magnific-relight", "   ", {}, ["SRC"]),
            # Style transfer missing style reference
            ("magnific-style-transfer", "oil paint", {}, ["SRC"]),
            # Creative upscaler out-of-range / invalid options
            ("magnific-upscale-creative", "", {"scale_factor": "3x"}, ["SRC"]),
            ("magnific-upscale-creative", "", {"creativity": -11}, ["SRC"]),
            ("magnific-upscale-creative", "", {"creativity": 11}, ["SRC"]),
            ("magnific-upscale-creative", "", {"creativity": True}, ["SRC"]),
            ("magnific-upscale-creative", "", {"hdr": 12}, ["SRC"]),
            ("magnific-upscale-creative", "", {"resemblance": -15}, ["SRC"]),
            ("magnific-upscale-creative", "", {"fractality": 1.5}, ["SRC"]),
            ("magnific-upscale-creative", "", {"optimized_for": "invalid"}, ["SRC"]),
            # Precision upscaler out-of-range / invalid options
            ("magnific-upscale-precision", "", {"scale_factor": 1}, ["SRC"]),
            ("magnific-upscale-precision", "", {"scale_factor": 17}, ["SRC"]),
            ("magnific-upscale-precision", "", {"scale_factor": "2x"}, ["SRC"]),
            ("magnific-upscale-precision", "", {"scale_factor": True}, ["SRC"]),
            ("magnific-upscale-precision", "", {"sharpen": -1}, ["SRC"]),
            ("magnific-upscale-precision", "", {"smart_grain": 101}, ["SRC"]),
            ("magnific-upscale-precision", "", {"ultra_detail": 105}, ["SRC"]),
            ("magnific-upscale-precision", "", {"flavor": "unknown"}, ["SRC"]),
            # Relight out-of-range / invalid options
            ("magnific-relight", "warm", {"light_transfer_strength": -1}, ["SRC"]),
            ("magnific-relight", "warm", {"light_transfer_strength": 101}, ["SRC"]),
            ("magnific-relight", "warm", {"interpolate_from_original": "yes"}, ["SRC"]),
            ("magnific-relight", "warm", {"change_background": 1}, ["SRC"]),
            ("magnific-relight", "warm", {"style": "neon"}, ["SRC"]),
            ("magnific-relight", "warm", {"preserve_details": "true"}, ["SRC"]),
            # Style transfer out-of-range / invalid options
            ("magnific-style-transfer", "", {"style_strength": -5}, ["SRC", "REF"]),
            ("magnific-style-transfer", "", {"style_strength": 101}, ["SRC", "REF"]),
            ("magnific-style-transfer", "", {"structure_strength": 150}, ["SRC", "REF"]),
            ("magnific-style-transfer", "", {"is_portrait": 0}, ["SRC", "REF"]),
            ("magnific-style-transfer", "", {"flavor": "nope"}, ["SRC", "REF"]),
            ("magnific-style-transfer", "", {"engine": "nope"}, ["SRC", "REF"]),
            # Oversized prompt
            ("magnific-upscale-creative", "x" * (magnific_models.MAX_PROMPT + 1), {}, ["SRC"]),
        ]
        for model, prompt, options, images in bad_cases:
            with self.subTest(model=model, options=options, images=len(images)):
                with self.assertRaises(StudioValueError) as caught:
                    magnific_models.request(model, prompt, options, images)
                self.assertEqual(getattr(caught.exception, "refusal_code", None), "VALIDATION")

        self.assertTrue(magnific_models.is_magnific_model("magnific-relight"))
        self.assertFalse(magnific_models.is_magnific_model("other-model"))
        with self.assertRaises(StudioValueError):
            magnific_models.valid_source("UNKNOWN")
        with self.assertRaises(StudioValueError):
            magnific_models.valid_target("UNKNOWN")


class AsyncLifecycleAndSecurityTests(unittest.TestCase):
    def _write_png(self, root, name="src.png"):
        path = Path(root) / name
        path.write_bytes(PNG)
        return {"path": str(path), "name": name}

    def test_key_scoped_to_api_host_persists_before_polling_and_downloads_formats(self):
        for fmt_bytes, expected_ext in ((PNG, ".png"), (JPEG, ".jpg"), (WEBP, ".webp")):
            with self.subTest(ext=expected_ext), tempfile.TemporaryDirectory() as root:
                src = self._write_png(root)
                events = []
                polled_when_events = []

                def on_poll():
                    polled_when_events.append(list(events))

                server = FakeMagnific(
                    endpoint="/image-upscaler",
                    statuses=("created", "in_progress", "completed"),
                    output_bytes=fmt_bytes,
                    use_result_url=(expected_ext == ".webp"),
                    on_poll=on_poll,
                )
                result = magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "Detail pass", {"scale_factor": "4x"},
                    [src], Path(root), events.append, StopSignal(), transport=server, poll_interval=0,
                )
                expected_name = f"image-1{expected_ext}"
                self.assertEqual(result, {"status": "ready", "progress": 100,
                                          "files": [expected_name], "thumbnail": expected_name})
                self.assertEqual((Path(root) / expected_name).read_bytes(), fmt_bytes)
                self.assertEqual(len(server.creates()), 1)
                self.assertEqual(server.bodies[0]["image"], base64.b64encode(PNG).decode("ascii"))
                self.assertFalse(server.bodies[0]["image"].startswith("data:"))
                # magnific_task must be emitted BEFORE the first poll call.
                self.assertTrue(polled_when_events)
                first_poll_seen = polled_when_events[0]
                saved = next((e for e in first_poll_seen if "magnific_task" in e), None)
                self.assertIsNotNone(saved, "magnific_task was not persisted before first poll")
                self.assertEqual(saved["magnific_task"], {"task_id": TASK, "endpoint": "/image-upscaler"})
                self.assertEqual((saved["task_id"], saved["status"], saved["progress"]), (TASK, "queued", 5))
                # x-freepik-api-key ONLY sent to api.freepik.com, NEVER to CDN download host!
                for call in server.calls:
                    if call["url"].startswith(BASE):
                        self.assertEqual(call["headers"].get("x-freepik-api-key"), KEY)
                        self.assertNotIn("Authorization", call["headers"])
                    else:
                        self.assertNotIn("x-freepik-api-key", call["headers"])
                        self.assertNotIn("Authorization", call["headers"])
                        self.assertFalse(call["service"])

    def test_style_transfer_and_team_gateway_bearer_renewal(self):
        with tempfile.TemporaryDirectory() as root:
            src = self._write_png(root, "source.png")
            ref = self._write_png(root, "style.png")
            binding = FakeBinding(team=True)
            server = FakeMagnific(endpoint="/image-style-transfer", base=TEAM_BASE, reject_first_auth=True)
            events = []
            result = magnific_media.generate(
                binding, "magnific-style-transfer", "Oil paint", {"style_strength": 90},
                [src, ref], Path(root), events.append, StopSignal(), transport=server, poll_interval=0,
            )
            self.assertEqual(result["status"], "ready")
            self.assertEqual(binding.renewals, 1)
            self.assertEqual(server.bodies[0]["reference_image"], base64.b64encode(PNG).decode("ascii"))
            # Team gateway receives Bearer token (never x-freepik-api-key); CDN receives neither.
            for call in server.calls:
                if call["url"].startswith(TEAM_BASE):
                    self.assertTrue(call["headers"].get("Authorization", "").startswith("Bearer "))
                    self.assertNotIn("x-freepik-api-key", call["headers"])
                else:
                    self.assertEqual(call["headers"], {})

    def test_failed_and_error_paths_redact_freepik_key_and_bearer_token(self):
        with tempfile.TemporaryDirectory() as root:
            src = self._write_png(root)
            # 1. Poll FAILED echoing personal key & header literal
            server = FakeMagnific(
                statuses=("FAILED",),
                poll_error={"message": f"Rejected x-freepik-api-key: {KEY} bare={KEY}"},
            )
            with self.assertRaises(GenerationError) as caught:
                magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "", {}, [src],
                    Path(root), lambda e: None, StopSignal(), transport=server, poll_interval=0,
                )
            self.assertNotIn(KEY, str(caught.exception))
            self.assertNotIn("x-freepik-api-key", str(caught.exception).lower())

            # 2. Create error echoing team Bearer token
            team_server = FakeMagnific(
                base=TEAM_BASE,
                create_error={"message": f"Upstream failed with Authorization: Bearer {TEAM_TOKEN}"},
            )
            with self.assertRaises(GenerationError) as team_err:
                magnific_media.generate(
                    FakeBinding(team=True), "magnific-upscale-creative", "", {}, [src],
                    Path(root), lambda e: None, StopSignal(), transport=team_server, poll_interval=0,
                )
            self.assertNotIn(TEAM_TOKEN, str(team_err.exception))

            # 3. Transport error echoing personal key
            err_server = FakeMagnific(transport_error=f"HTTP 500 x-freepik-api-key={KEY}")
            with self.assertRaises(GenerationError) as trans_err:
                magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "", {}, [src],
                    Path(root), lambda e: None, StopSignal(), transport=err_server, poll_interval=0,
                )
            self.assertNotIn(KEY, str(trans_err.exception))

    def test_invalid_magic_bytes_expired_link_missing_task_and_body_cap(self):
        with tempfile.TemporaryDirectory() as root:
            src = self._write_png(root)
            # Invalid magic bytes (HTML instead of image)
            with self.assertRaises(GenerationError):
                magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "", {}, [src], Path(root),
                    lambda e: None, StopSignal(), transport=FakeMagnific(output_bytes=b"<html>not image</html>"),
                    poll_interval=0,
                )
            # Expired download link -> final GenerationError (NOT MonitoringPaused), names task id
            with self.assertRaises(GenerationError) as expired:
                magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "", {}, [src], Path(root),
                    lambda e: None, StopSignal(), transport=FakeMagnific(download_status=403), poll_interval=0,
                )
            self.assertNotIsInstance(expired.exception, fal_video.MonitoringPaused)
            self.assertIn(TASK, str(expired.exception))
            # Non-HTTPS output URL refused before transport download
            with self.assertRaises(GenerationError) as insecure:
                magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "", {}, [src], Path(root),
                    lambda e: None, StopSignal(),
                    transport=FakeMagnific(cdn_url="http://cdn.freepik.com/out.png"), poll_interval=0,
                )
            self.assertNotIsInstance(insecure.exception, fal_video.MonitoringPaused)
            # Missing task_id on submit
            with self.assertRaises(GenerationError) as no_id:
                magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "", {}, [src], Path(root),
                    lambda e: None, StopSignal(), transport=FakeMagnific(task=""), poll_interval=0,
                )
            self.assertIn("Freepik", str(no_id.exception))
            # Body cap refuses before any HTTP call
            server = FakeMagnific()
            with patch.object(magnific_media, "MAX_BODY", 50), self.assertRaises(GenerationError) as big:
                magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "", {}, [src], Path(root),
                    lambda e: None, StopSignal(), transport=server, poll_interval=0,
                )
            self.assertIn("too large", str(big.exception))
            self.assertEqual(server.calls, [])
            self.assertLess(magnific_media.MAX_TEAM_BODY, 32 * 2 ** 20)

    def test_closing_pauses_and_follow_resumes_without_resubmit_and_enforces_allowlist(self):
        with tempfile.TemporaryDirectory() as root:
            src = self._write_png(root)
            events = []
            signal = StopSignal()
            signal.closing = True

            def emit(event):
                events.append(event)
                if "magnific_task" in event:
                    signal.set()

            first_server = FakeMagnific(endpoint="/image-relight", statuses=("CREATED",))
            with self.assertRaises(fal_video.MonitoringPaused):
                magnific_media.generate(
                    FakeBinding(), "magnific-relight", "Dramatic rim", {}, [src],
                    Path(root), emit, signal, transport=first_server, poll_interval=0,
                )
            self.assertEqual(len(first_server.creates()), 1)
            saved_record = next(e["magnific_task"] for e in events if "magnific_task" in e)

            # Restart resume calls follow() directly: ZERO POST / re-submit calls!
            resume_server = FakeMagnific(endpoint="/image-relight", statuses=("IN_PROGRESS", "COMPLETED"))
            result = magnific_media.follow(
                FakeBinding(), saved_record, Path(root), lambda e: None, StopSignal(),
                transport=resume_server, poll_interval=0,
            )
            self.assertEqual(result["status"], "ready")
            self.assertEqual(resume_server.creates(), [])
            self.assertGreaterEqual(len(resume_server.polls()), 2)

            # Endpoint allowlist and task_id validation block tampered saved records before any HTTP call
            tampered_server = FakeMagnific()
            for bad_record in (
                "not-a-dict",
                {"task_id": TASK, "endpoint": "/evil-endpoint"},
                {"task_id": TASK, "endpoint": "/../account/keys"},
                {"task_id": TASK, "endpoint": "https://evil.example/steal"},
                {"task_id": "../escape", "endpoint": "/image-upscaler"},
                {"task_id": "", "endpoint": "/image-upscaler"},
                {"task_id": "a" * 161, "endpoint": "/image-upscaler"},
            ):
                with self.subTest(bad_record=bad_record), self.assertRaises(GenerationError):
                    magnific_media.follow(
                        FakeBinding(), bad_record, Path(root), lambda e: None, StopSignal(),
                        transport=tampered_server, poll_interval=0,
                    )
            self.assertEqual(tampered_server.calls, [])

    def test_terminal_vs_transient_polls_and_pre_submit_cancel(self):
        with tempfile.TemporaryDirectory() as root:
            src = self._write_png(root)
            cancel = StopSignal()
            cancel.set()
            server = FakeMagnific()
            with self.assertRaises(GenerationCancelled):
                magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "", {}, [src],
                    Path(root), lambda e: None, cancel, transport=server, poll_interval=0,
                )
            self.assertEqual(server.calls, [])

            with self.assertRaises(GenerationError) as gone:
                magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "", {}, [src],
                    Path(root), lambda e: None, StopSignal(),
                    transport=FakeMagnific(poll_http_status=404), poll_interval=0,
                )
            self.assertNotIsInstance(gone.exception, fal_video.MonitoringPaused)

            with self.assertRaises(fal_video.MonitoringPaused):
                magnific_media.generate(
                    FakeBinding(), "magnific-upscale-creative", "", {}, [src],
                    Path(root), lambda e: None, StopSignal(),
                    transport=FakeMagnific(failing_polls=fal_video.STATUS_FAILURES), poll_interval=0,
                )

            ok = magnific_media.generate(
                FakeBinding(), "magnific-upscale-creative", "", {}, [src],
                Path(root), lambda e: None, StopSignal(),
                transport=FakeMagnific(failing_polls=2), poll_interval=0,
            )
            self.assertEqual(ok["status"], "ready")


# --- Stub Blender fixtures for magnific_ops tests (zero real bpy required) ---

class _StubImage:
    def __init__(self, path="", name="Image", data=b"", has_data=True):
        self.filepath = path
        self.filepath_raw = path
        self.name = name
        self.packed_file = None
        self.has_data = has_data
        self._raw = data or (Path(path).read_bytes() if path and Path(path).is_file() else b"")
        self.pack_calls = 0

    def pack(self):
        self.pack_calls += 1
        self.packed_file = SimpleNamespace(data=self._raw)

    def save_render(self, out_path, scene=None):
        Path(out_path).write_bytes(self._raw or PNG)


class _StubImages:
    def __init__(self, initial=None):
        self.by_name = dict(initial or {})
        self.loaded = []

    def get(self, name):
        return self.by_name.get(name)

    def load(self, filepath, check_existing=False):
        img = _StubImage(filepath, Path(filepath).name)
        self.loaded.append(img)
        self.by_name[img.name] = img
        return img


class _StubNodeList(list):
    def __init__(self, items=()):
        super().__init__(items)
        self.active = None

    def new(self, bl_idname):
        ntype = {"ShaderNodeTexImage": "TEX_IMAGE", "CompositorNodeImage": "IMAGE"}.get(bl_idname, bl_idname)
        node = SimpleNamespace(
            bl_idname=bl_idname, type=ntype, name=bl_idname, label=bl_idname,
            image=None, outputs={"Color": SimpleNamespace(name="Color")}, inputs={},
        )
        self.append(node)
        return node


class _StubLinkList(list):
    def new(self, from_socket, to_socket):
        link = SimpleNamespace(from_socket=from_socket, to_socket=to_socket,
                               from_node=getattr(from_socket, "node", None),
                               to_node=getattr(to_socket, "node", None))
        self.append(link)
        return link


class _StubNodeTree:
    def __init__(self, nodes=(), links=()):
        self.nodes = _StubNodeList(nodes)
        self.links = _StubLinkList(links)


def _stub_bpy(*, image_editor_spaces=(), scene=None, active_object=None, render_result=None, opengl_bytes=PNG):
    images = _StubImages({"Render Result": render_result} if render_result is not None else {})
    materials = []
    node_groups = []

    def new_material(name="Material"):
        mat = SimpleNamespace(name=name, library=None, use_nodes=True, node_tree=_StubNodeTree())
        materials.append(mat)
        return mat

    def new_node_group(name, kind):
        group = _StubNodeTree()
        group.name, group.bl_idname = name, kind
        node_groups.append(group)
        return group

    def opengl(write_still=False):
        if write_still and scene is not None:
            Path(scene.render.filepath).write_bytes(opengl_bytes)
        return {"FINISHED"}

    areas = []
    for sp in image_editor_spaces:
        area = SimpleNamespace(type="IMAGE_EDITOR", spaces=[sp], redraws=0)
        area.tag_redraw = lambda a=area: setattr(a, "redraws", a.redraws + 1)
        areas.append(area)
    window = SimpleNamespace(screen=SimpleNamespace(areas=areas))
    context = SimpleNamespace(
        window_manager=SimpleNamespace(windows=[window]),
        space_data=None,
        scene=scene,
        active_object=active_object,
        object=active_object,
    )
    return SimpleNamespace(
        data=SimpleNamespace(
            images=images,
            materials=SimpleNamespace(new=new_material, created=materials),
            node_groups=SimpleNamespace(new=new_node_group, created=node_groups),
        ),
        context=context,
        ops=SimpleNamespace(render=SimpleNamespace(opengl=opengl)),
        path=SimpleNamespace(abspath=lambda p: p),
    )


class BlenderOpsRoutingTests(unittest.TestCase):
    def test_deliver_result_image_editor_material_compositor_and_studio_library(self):
        with tempfile.TemporaryDirectory() as root:
            out_img = Path(root) / "image-1.png"
            out_img.write_bytes(PNG)

            # 1. IMAGE_EDITOR: loads, packs, assigns to open spaces, redraws
            space = SimpleNamespace(type="IMAGE_EDITOR", image=None)
            bpy_mod = _stub_bpy(image_editor_spaces=[space])
            landed = magnific_ops.deliver_result(bpy_mod, bpy_mod.context, "IMAGE_EDITOR", str(out_img))
            self.assertIs(space.image, landed)
            self.assertEqual(landed.name, "Magnific Result")
            self.assertEqual(landed.pack_calls, 1)
            self.assertIsNotNone(landed.packed_file)
            self.assertEqual(bpy_mod.context.window_manager.windows[0].screen.areas[0].redraws, 1)

            # 2. MATERIAL: explicit node_name, active node, BSDF Base Color link, and auto-create fallback
            named_tex = SimpleNamespace(type="TEX_IMAGE", bl_idname="ShaderNodeTexImage", name="AlbedoTex", image=None)
            other_tex = SimpleNamespace(type="TEX_IMAGE", bl_idname="ShaderNodeTexImage", name="OtherTex", image=None)
            base_sock = SimpleNamespace(name="Base Color", is_linked=True, links=[SimpleNamespace(from_node=other_tex)])
            bsdf = SimpleNamespace(type="BSDF_PRINCIPLED", bl_idname="ShaderNodeBsdfPrincipled",
                                   inputs={"Base Color": base_sock})
            tree = _StubNodeTree([named_tex, other_tex, bsdf])
            mat = SimpleNamespace(name="Mat", library=None, use_nodes=True, node_tree=tree)
            obj = SimpleNamespace(name="Cube", library=None, material_slots=[SimpleNamespace(material=mat)],
                                  active_material=mat)
            bpy_mod = _stub_bpy(active_object=obj)

            # 2a. Explicit node_name wins
            node = magnific_ops.deliver_result(bpy_mod, bpy_mod.context, "MATERIAL", str(out_img), node_name="AlbedoTex")
            self.assertIs(node, named_tex)
            self.assertEqual(node.image.pack_calls, 1)

            # 2b. Active TEX_IMAGE wins when node_name omitted
            tree.nodes.active = other_tex
            node = magnific_ops.deliver_result(bpy_mod, bpy_mod.context, "MATERIAL", str(out_img))
            self.assertIs(node, other_tex)

            # 2c. First TEX_IMAGE feeding Principled BSDF Base Color wins when no active node
            tree.nodes.active = None
            other_tex.image = None
            node = magnific_ops.deliver_result(bpy_mod, bpy_mod.context, "MATERIAL", str(out_img))
            self.assertIs(node, other_tex)
            self.assertIsNotNone(other_tex.image)

            # 2d. Creates new TEX_IMAGE node and links to Principled BSDF Base Color when none exists
            unlinked_base = SimpleNamespace(name="Base Color", is_linked=False, links=[])
            bsdf_clean = SimpleNamespace(type="BSDF_PRINCIPLED", bl_idname="ShaderNodeBsdfPrincipled",
                                         inputs={"Base Color": unlinked_base})
            empty_tree = _StubNodeTree([bsdf_clean])
            empty_mat = SimpleNamespace(name="EmptyMat", library=None, use_nodes=True, node_tree=empty_tree)
            empty_obj = SimpleNamespace(name="Sphere", library=None, material_slots=[], active_material=empty_mat)
            created = magnific_ops.deliver_result(bpy_mod, bpy_mod.context, "MATERIAL", str(out_img), obj=empty_obj)
            self.assertEqual(created.type, "TEX_IMAGE")
            self.assertIsNotNone(created.image.packed_file)
            self.assertEqual(len(empty_tree.links), 1)

            # 3. COMPOSITOR: classic use_nodes/node_tree AND Blender 5.3 compositing_node_group
            classic_tree = _StubNodeTree()
            classic_scene = SimpleNamespace(use_nodes=False, node_tree=classic_tree,
                                            render=SimpleNamespace(use_compositing=False))
            bpy_classic = _stub_bpy(scene=classic_scene)
            comp_node = magnific_ops.deliver_result(bpy_classic, bpy_classic.context, "COMPOSITOR", str(out_img))
            self.assertTrue(classic_scene.use_nodes)
            self.assertTrue(classic_scene.render.use_compositing)
            self.assertEqual(comp_node.name, "Magnific Result")
            self.assertIsNotNone(comp_node.image.packed_file)
            # Re-running updates the existing node instead of duplicating it
            comp_node_2 = magnific_ops.deliver_result(bpy_classic, bpy_classic.context, "COMPOSITOR", str(out_img))
            self.assertIs(comp_node_2, comp_node)
            self.assertEqual(len(classic_tree.nodes), 1)

            # Blender 5.3 compositing_node_group (initially None -> created via node_groups.new)
            scene_53 = SimpleNamespace(compositing_node_group=None, render=SimpleNamespace(use_compositing=False))
            bpy_53 = _stub_bpy(scene=scene_53)
            node_53 = magnific_ops.deliver_result(bpy_53, bpy_53.context, "COMPOSITOR", str(out_img), name="Relit")
            self.assertIsNotNone(scene_53.compositing_node_group)
            self.assertEqual(node_53.name, "Relit")
            self.assertIsNotNone(node_53.image.packed_file)

            # 4. STUDIO_LIBRARY: no-op returning validated path
            returned = magnific_ops.deliver_result(bpy_mod, bpy_mod.context, "STUDIO_LIBRARY", str(out_img))
            self.assertEqual(returned, str(out_img))

    def test_capture_source_image_viewport_render_result_and_material_texture(self):
        with tempfile.TemporaryDirectory() as root:
            # 1. VIEWPORT capture restores scene render settings
            render = SimpleNamespace(filepath="/orig/out.exr", image_settings=SimpleNamespace(file_format="OPEN_EXR"))
            scene = SimpleNamespace(render=render)
            bpy_mod = _stub_bpy(scene=scene, opengl_bytes=PNG)
            vp_out = Path(root) / "vp.png"
            self.assertEqual(magnific_ops.capture_source_image(bpy_mod, bpy_mod.context, "VIEWPORT", vp_out), str(vp_out))
            self.assertEqual(vp_out.read_bytes(), PNG)
            self.assertEqual((render.filepath, render.image_settings.file_format), ("/orig/out.exr", "OPEN_EXR"))

            # 2. RENDER_RESULT capture + missing Render Result refusal
            rr_img = _StubImage(name="Render Result", data=PNG, has_data=True)
            bpy_rr = _stub_bpy(scene=scene, render_result=rr_img)
            rr_out = Path(root) / "render.png"
            magnific_ops.capture_source_image(bpy_rr, bpy_rr.context, "RENDER_RESULT", rr_out)
            self.assertEqual(rr_out.read_bytes(), PNG)
            with self.assertRaises(ValueError):
                magnific_ops.capture_source_image(_stub_bpy(scene=scene), None, "RENDER_RESULT", Path(root) / "none.png")

            # 3. MATERIAL_TEXTURE capture from packed texture bytes & from external file
            packed_img = _StubImage(name="Baked", data=PNG)
            packed_img.pack()
            tex_node = SimpleNamespace(type="TEX_IMAGE", bl_idname="ShaderNodeTexImage", name="BakeTex", image=packed_img)
            mat = SimpleNamespace(name="Mat", library=None, node_tree=_StubNodeTree([tex_node]))
            obj = SimpleNamespace(name="Mesh", library=None, material_slots=[], active_material=mat)
            bpy_mat = _stub_bpy(scene=scene, active_object=obj)
            mat_out = Path(root) / "mat_packed.png"
            magnific_ops.capture_source_image(bpy_mat, bpy_mat.context, "MATERIAL_TEXTURE", mat_out, node_name="BakeTex")
            self.assertEqual(mat_out.read_bytes(), PNG)

            ext_file = Path(root) / "external.png"
            ext_file.write_bytes(JPEG)
            tex_node.image = _StubImage(path=str(ext_file), name="ExtTex")
            ext_out = Path(root) / "mat_ext.png"
            magnific_ops.capture_source_image(bpy_mat, bpy_mat.context, "MATERIAL_TEXTURE", ext_out)
            self.assertEqual(ext_out.read_bytes(), JPEG)

    def test_module_hygiene_line_caps_zero_as_pointer_and_disclosure_gate(self):
        limits = {"magnific_models.py": 240, "magnific_media.py": 340, "magnific_ops.py": 320}
        for name, cap in limits.items():
            source = (ADDON / name).read_text(encoding="utf-8")
            with self.subTest(module=name):
                self.assertLessEqual(len(source.splitlines()), cap)
                self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", source)
                self.assertNotIn("as_pointer(", source)
                tree = ast.parse(source)
                if name in {"magnific_models.py", "magnific_media.py"}:
                    imported = {alias.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                                for alias in n.names} | {n.module for n in ast.walk(tree)
                                                         if isinstance(n, ast.ImportFrom) and n.module}
                    self.assertNotIn("bpy", imported)
        ops_source = (ADDON / "magnific_ops.py").read_text(encoding="utf-8")
        self.assertIn("dialog_disclosure.Dialog", ops_source)
        self.assertIn("dialog_disclosure.still_fits", ops_source)


if __name__ == "__main__":
    unittest.main()
