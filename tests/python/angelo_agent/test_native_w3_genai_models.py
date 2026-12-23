# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wave 3 GenAI models & canonical Fal <-> BytePlus <-> Tripo/Meshy route mapping tests. No Blender."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from host_waits import CAP_S  # noqa: E402

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    byteplus_models, byteplus_video, fal_3d, fal_image, fal_models, fal_queue, fal_video,
    flow_graph, flow_prices, media_disclosure, model_routes, providers_page_model,
    studio_approvals, studio_controls, studio_generation, studio_state, video_resume,
)
from angelo_agent.api_connections import CheckResult, ConnectionCheckError, check_connection  # noqa: E402
from angelo_agent.generative import GenerationBinding  # noqa: E402
from angelo_agent.provider_registry import SPECS, model_kind  # noqa: E402
from angelo_agent.studio_agent import StudioAgent  # noqa: E402
from angelo_agent.studio_generation import StudioJobs, image_payload, validate_generation  # noqa: E402
from angelo_agent.studio_state import StudioLibrary, image_dimensions, model_options  # noqa: E402
from test_native_fal_3d import GLB  # noqa: E402
from test_native_fal_video import SCHEMAS, satisfies  # noqa: E402
from test_native_fal_video_jobs import PNG  # noqa: E402

URL = "https://v3b.fal.media/files/ref.png"
KEY = "fal-fixture-key:0123456789abcdef"
REQUEST = "019a1b2c-3d4e-7f80-9a1b-2c3d4e5f6a7b"
CONN_FAL = "11111111-1111-4111-8111-111111111111"
CONN_BP = "22222222-2222-4222-8222-222222222222"


def wait_jobs(jobs):
    deadline = time.monotonic() + CAP_S
    while jobs.active and time.monotonic() < deadline:
        jobs.pump()
        time.sleep(0.01)
    jobs.pump()


def fal_binding(team=False):
    models = tuple(m["id"] for m in SPECS["fal_api"]["models"])
    if team:
        tokens = type("Tokens", (), {"access_token": lambda self, stale="", owner=None: "team-token-1",
                                     "redact": lambda self, text: text.replace("team-token-1", "[REDACTED]")})()
        return GenerationBinding(CONN_FAL, "fal_team", models, True, "", "https://gateway.example/v1/fal", tokens, "org")
    return GenerationBinding(CONN_FAL, "fal_api", models, True, KEY)


class BytePlusSeedreamTests(unittest.TestCase):
    def test_seedream_models_registered_and_inherited_by_team(self):
        for mode in ("seedream_api", "seedream_team"):
            images = [m for m in SPECS[mode]["models"] if model_kind(mode, m["id"]) == "IMAGE"]
            self.assertEqual([m["id"] for m in images], [
                "dola-seedream-5-5-261028",
                "dola-seedream-5-0-pro-260628",
                "dola-seedream-5-0-flash-260915",
            ])
            self.assertTrue(images[0]["default"])
            self.assertFalse(images[1]["default"])
            self.assertFalse(images[2]["default"])

    def test_seedream_per_model_resolutions_dimensions_and_payload(self):
        self.assertEqual(studio_controls.capabilities("seedream_api", "dola-seedream-5-5-261028")["resolution"],
                         ["1K", "2K", "4K"])
        self.assertEqual(studio_controls.capabilities("seedream_api", "dola-seedream-5-0-pro-260628")["resolution"],
                         ["1K", "2K"])
        self.assertEqual(studio_controls.capabilities("seedream_team", "dola-seedream-5-0-pro-260628")["resolution"],
                         ["1K", "2K"])
        self.assertEqual(studio_controls.capabilities("seedream_api", "dola-seedream-5-0-flash-260915")["resolution"],
                         ["1K", "2K"])
        self.assertEqual(image_dimensions("1:1", "1K", "", "seedream_api", "dola-seedream-5-5-261028"), "1024x1024")
        self.assertEqual(image_dimensions("16:9", "1K", "", "seedream_api", "dola-seedream-5-5-261028"), "1360x768")
        # BytePlus caps Seedream 5.5 at 8,294,400 pixels: 4K square is 2880x2880, never 4096x4096 (AUD-W3-03a).
        self.assertEqual(image_dimensions("1:1", "4K", "", "seedream_api", "dola-seedream-5-5-261028"), "2880x2880")
        self.assertEqual(image_dimensions("1:1", "4K", "", "seedream_team", "dola-seedream-5-5-261028"), "2880x2880")
        self.assertEqual(image_dimensions("16:9", "4K", "", "seedream_api", "dola-seedream-5-5-261028"), "3840x2160")
        self.assertEqual(image_dimensions("1:1", "1K", "", "seedream_api", "dola-seedream-5-0-pro-260628"), "1024x1024")
        # Every preset for every direct Seedream model stays strictly within its documented pixel bounds.
        from angelo_agent.provider_registry import SEEDREAM_IMAGE_CONTROLS
        for model, ctrl in SEEDREAM_IMAGE_CONTROLS.items():
            for mode in ("seedream_api", "seedream_team"):
                for res in ctrl["resolution"]:
                    for aspect in ("1:1", "16:9", "9:16", "4:3", "3:4"):
                        w, h = map(int, image_dimensions(aspect, res, "", mode, model).split("x"))
                        self.assertTrue(ctrl["min_pixels"] <= w * h <= ctrl["max_pixels"], (model, mode, res, aspect, w, h))
                        self.assertLessEqual(max(w, h), 8192)
        validate_generation("seedream_api", "dola-seedream-5-5-261028", "A fox", {"aspect": "1:1", "resolution": "1K"}, [])
        validate_generation("seedream_api", "dola-seedream-5-0-pro-260628", "A fox", {"resolution": "1K"}, [])
        body = image_payload("seedream_api", "dola-seedream-5-5-261028", "A fox", {"aspect": "1:1", "resolution": "4K"}, [])
        self.assertEqual((body["model"], body["size"], body["output_format"]),
                         ("dola-seedream-5-5-261028", "2880x2880", "png"))
        with self.assertRaises(ValueError):
            validate_generation("seedream_api", "dola-seedream-5-5-261028", "A fox", {"size": "4096x4096"}, [])
        with self.assertRaises(ValueError):
            validate_generation("seedream_api", "dola-seedream-5-0-pro-260628", "A fox", {"resolution": "4K"}, [])
        with self.assertRaises(ValueError):
            validate_generation("seedream_api", "dola-seedream-5-0-pro-260628", "A fox", {"size": "3072x2048"}, [])
        with self.assertRaises(ValueError):
            validate_generation("seedream_api", "dola-seedream-5-0-flash-260915", "A fox", {"resolution": "4K"}, [])

    def test_seedream_pricing_personal_and_team(self):
        for mode in ("seedream_api", "seedream_team"):
            # Seedream 5.5: pixel tier + $0.008 per input reference (AUD-W3-02b).
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"resolution": "1K"}, 0), 0.020)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"resolution": "1K"}, 1), 0.028)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"resolution": "2K"}, 0), 0.035)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"resolution": "2K"}, 1), 0.043)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"resolution": "2K"}, 4), 0.067)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"resolution": "4K"}, 0), 0.079)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"resolution": "4K"}, 4), 0.111)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"size": "2048x1024"}, 0), 0.020)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"size": "2048x1024"}, 2), 0.036)
            self.assertIsNone(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"size": "4096x4096"}, 0))
            self.assertIsNone(flow_prices.estimate(mode, "dola-seedream-5-5-261028", {"resolution": "2K"}, 5))
            # Seedream 5.0 Pro: 1K <= 1536x1536 ($0.045) / 2K ($0.09), first input free, +$0.003 each extra.
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-0-pro-260628", {"resolution": "1K"}, 0), 0.045)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-0-pro-260628", {"resolution": "1K"}, 1), 0.045)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-0-pro-260628", {"resolution": "1K"}, 4), 0.054)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-0-pro-260628", {"size": "1536x1536"}, 0), 0.045)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-0-pro-260628", {"size": "1552x1536"}, 0), 0.09)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-0-pro-260628", {"resolution": "2K"}, 0), 0.09)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-0-pro-260628", {"resolution": "2K"}, 1), 0.09)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-0-pro-260628", {"resolution": "2K"}, 4), 0.099)
            self.assertIsNone(flow_prices.estimate(mode, "dola-seedream-5-0-pro-260628", {"resolution": "4K"}, 0))
            # Seedream 5.0 Flash: flat $0.018 within bounds.
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-0-flash-260915", {"resolution": "1K"}, 0), 0.018)
            self.assertEqual(flow_prices.estimate(mode, "dola-seedream-5-0-flash-260915", {"resolution": "2K"}, 4), 0.018)
            self.assertIsNone(flow_prices.estimate(mode, "dola-seedream-5-0-flash-260915", {"resolution": "4K"}, 0))
        # Approval price path reflects reference count (0 vs 1 vs 4 references, plus AI render's 1 captured view).
        from angelo_agent import ai_render, studio_agent_3d
        choice = {"mode": "seedream_api", "id": "dola-seedream-5-5-261028", "name": "Seedream 5.5", "account": "BP"}
        self.assertEqual(studio_agent_3d.image_price_note(choice, {"resolution": "2K"}, []), " · ≈ $0.04")
        self.assertEqual(studio_agent_3d.image_price_note(choice, {"resolution": "2K"}, [{}] * 4), " · ≈ $0.07")
        self.assertEqual(media_disclosure.image_price(choice, {"resolution": "2K", "references": [{}] * 4})[0], 0.067)
        self.assertEqual(ai_render.price(choice, "16:9"), 0.043)


class FalSeedreamImageTests(unittest.TestCase):
    def test_fal_image_models_registered_and_team_parity(self):
        for mode in ("fal_api", "fal_team"):
            images = [m["id"] for m in SPECS[mode]["models"] if model_kind(mode, m["id"]) == "IMAGE"]
            self.assertEqual(images, ["seedream-5.5", "seedream-5.0-pro", "seedream-5.0-flash"])
            self.assertEqual([m["id"] for m in SPECS[mode]["models"] if m["default"]], [fal_models.DEFAULT_MODEL])
        self.assertTrue({"seedream-5.5", "seedream-5.0-pro", "seedream-5.0-flash"} <=
                        {m["id"] for m in model_options("IMAGE", [], {}) if m["mode"] == "fal_api"})

    def test_every_fal_image_body_satisfies_schema_and_allowlists(self):
        for model, spec in fal_image.MODELS.items():
            self.assertEqual(fal_queue.endpoints_of(model), {spec["text"], spec["edit"]})
            for images in ((), (URL,), (URL, URL)):
                for res in spec["resolutions"]:
                    for aspect in ("1:1", "16:9", "9:16", "4:3", "3:4"):
                        bgs = spec["background"] or ("",)
                        for bg in bgs:
                            opts = {"aspect": aspect, "resolution": res, **({"background": bg} if bg else {})}
                            with self.subTest(model=model, refs=len(images), res=res, aspect=aspect, bg=bg):
                                endpoint, body = fal_image.request(model, "A red vase", opts, images)
                                self.assertEqual(endpoint, spec["edit"] if images else spec["text"])
                                self.assertTrue(fal_queue.admitted(endpoint))
                                self.assertEqual(fal_queue.app_of(endpoint), "bytedance/seedream")
                                schema = SCHEMAS[endpoint]
                                self.assertFalse(set(schema["required"]) - set(body))
                                for key, value in body.items():
                                    self.assertIn(key, schema["properties"])
                                    self.assertTrue(satisfies(value, schema["properties"][key]), (key, value))
                                px = body["image_size"]["width"] * body["image_size"]["height"]
                                self.assertTrue(spec["min_pixels"] <= px <= spec["max_pixels"], (px, spec))
                                self.assertEqual(body["output_format"], "png")

    def test_fal_image_refusals_and_controls(self):
        with self.assertRaises(ValueError):
            fal_image.validate("seedream-5.5", "   ", {})
        with self.assertRaises(ValueError):
            fal_image.validate("seedream-5.5", "a", {}, [URL] * 5)
        with self.assertRaises(ValueError):
            fal_image.validate("seedream-5.5", "a", {"size": "4096x4096"})   # Exceeds 8,294,400 px
        with self.assertRaises(ValueError):
            fal_image.validate("seedream-5.5", "a", {"size": "9216x768"})   # Exceeds 8192 decoder per-side bound
        self.assertIsNone(flow_prices.estimate("fal_api", "seedream-5.5", {"size": "9216x768"}, 0))
        # Boundary parity between request validator and download decoder (AUD-W3-03b, held-out portrait & exact limit).
        for dims, ok in (("8192x512", True), ("512x8192", True), ("8208x512", False), ("512x8208", False), ("9216x768", False)):
            w, h = map(int, dims.split("x"))
            png_hdr = PNG[:16] + w.to_bytes(4, "big") + h.to_bytes(4, "big") + PNG[24:]
            with self.subTest(dims=dims, ok=ok):
                if ok:
                    self.assertEqual(fal_image.dimensions("seedream-5.5", override=dims), (w, h))
                    self.assertEqual(studio_generation.validated_image(png_hdr), ".png")
                else:
                    with self.assertRaises(ValueError):
                        fal_image.dimensions("seedream-5.5", override=dims)
                    with self.assertRaises(Exception):
                        studio_generation.validated_image(png_hdr)
        with self.assertRaises(ValueError):
            fal_image.validate("seedream-5.0-pro", "a", {"resolution": "4K"})
        with self.assertRaises(ValueError):
            fal_image.validate("seedream-5.0-flash", "a", {"resolution": "4K"})
        with self.assertRaises(ValueError):
            studio_controls.generation_options("fal_api", "seedream-5.0-pro", {"background": "transparent"})
        self.assertEqual(studio_controls.generation_options("fal_api", "seedream-5.5", {"background": "transparent"})["background"],
                         "transparent")

    def test_fal_image_pricing(self):
        for mode in ("fal_api", "fal_team"):
            self.assertEqual(flow_prices.estimate(mode, "seedream-5.5", {"resolution": "1K"}, 0), 0.03)
            self.assertEqual(flow_prices.estimate(mode, "seedream-5.5", {"resolution": "2K"}, 0), 0.0525)
            self.assertEqual(flow_prices.estimate(mode, "seedream-5.5", {"resolution": "4K"}, 0), 0.1185)
            self.assertEqual(flow_prices.estimate(mode, "seedream-5.5", {"resolution": "2K"}, 2), 0.0765)
            self.assertEqual(flow_prices.estimate(mode, "seedream-5.0-pro", {"resolution": "1K"}, 0), 0.0675)
            self.assertEqual(flow_prices.estimate(mode, "seedream-5.0-pro", {"size": "1536x1536"}, 0), 0.0675)
            self.assertEqual(flow_prices.estimate(mode, "seedream-5.0-pro", {"resolution": "2K"}, 0), 0.135)
            self.assertEqual(flow_prices.estimate(mode, "seedream-5.0-pro", {"resolution": "2K"}, 3), 0.144)
            self.assertEqual(flow_prices.estimate(mode, "seedream-5.0-flash", {"resolution": "1K"}, 0), 0.027)
            self.assertEqual(flow_prices.estimate(mode, "seedream-5.0-flash", {"resolution": "2K"}, 2), 0.027)

    def test_fal_image_job_end_to_end_and_team_gateway(self):
        for team in (False, True):
            with self.subTest(team=team), tempfile.TemporaryDirectory() as root:
                calls = []
                queued = f"https://queue.fal.run/bytedance/seedream/requests/{REQUEST}"
                ref = Path(root) / "ref.png"
                ref.write_bytes(PNG)

                def transport(url, body=None, headers=None, service=False, method=None, accept=(200, 201), limit=None, timeout=None):
                    calls.append((method or ("POST" if body is not None else "GET"), url, json.loads(body) if body and isinstance(body, bytes) and url.endswith(("edit", "text-to-image")) else None))
                    if "storage/upload/initiate" in url:
                        return json.dumps({"upload_url": "https://storage.example/u", "file_url": URL}).encode()
                    if url == "https://storage.example/u":
                        return b""
                    if url.endswith("/status"):
                        return json.dumps({"status": "COMPLETED", "request_id": REQUEST}).encode()
                    if url.endswith(f"/requests/{REQUEST}"):
                        return json.dumps({"images": [{"url": "https://v3b.fal.media/files/out.png"}]}).encode()
                    if url == "https://v3b.fal.media/files/out.png":
                        return PNG
                    if url.endswith("/bytedance/seedream/v5.5/edit") or url.endswith("/bytedance/seedream/v5.5/text-to-image"):
                        return json.dumps({"request_id": REQUEST, "status": "IN_QUEUE",
                                           "status_url": queued + "/status", "response_url": queued,
                                           "cancel_url": queued + "/cancel"}).encode()
                    raise AssertionError("unexpected " + url)

                library = StudioLibrary(Path(root) / "lib")
                jobs = StudioJobs(library, transport)
                asset = library.add("IMAGE", "A glass cube", "Seedream 5.5", CONN_FAL, mode="fal_api", model_id="seedream-5.5")
                refs = [{"path": str(ref), "name": "ref"}] if not team else []
                with patch.object(fal_video, "POLL_SECONDS", 0):
                    jobs.start(asset, fal_binding(team=team), {"aspect": "16:9", "resolution": "4K", "background": "transparent"}, refs)
                    wait_jobs(jobs)
                done = library.assets[asset["id"]]
                self.assertEqual((done["status"], done["files"], done["thumbnail"]), ("ready", ["image-1.png"], "image-1.png"))
                self.assertEqual(library.checked_file(done, "image-1.png").read_bytes(), PNG)
                submit = next(c for c in calls if c[0] == "POST" and ("/edit" in c[1] or "/text-to-image" in c[1]))
                if team:
                    self.assertEqual(submit[1], "https://gateway.example/v1/fal/bytedance/seedream/v5.5/text-to-image")
                else:
                    self.assertEqual(submit[1], "https://queue.fal.run/bytedance/seedream/v5.5/edit")
                    self.assertEqual(submit[2]["image_urls"], [URL])
                self.assertEqual(submit[2]["background"], "transparent")
        self.assertIs(fal_video.saver("IMAGE"), fal_video.save_image)
        self.assertIn("image", video_resume._notice({"kind": "IMAGE", "mode": "fal_api"}, video_resume.RECONNECT))
        self.assertEqual(studio_state.card_status({"kind": "IMAGE", "status": "downloading", "mode": "fal_api"}),
                         "Downloading image…")

    def test_fal_image_restart_safe_manifest_recovery_and_tamper_rejection(self):
        """AUD-W3-03c: completed fal images (1..4) recover across restart without polling fal; tampering fails closed."""
        import hashlib
        import os
        from angelo_agent import change_clock, studio_claims
        from angelo_agent.studio_http import GenerationError
        png2 = PNG + b"\x00"   # Distinct valid PNG bytes for a 2-image output.
        with tempfile.TemporaryDirectory() as root:
            library = StudioLibrary(Path(root) / "lib")
            asset = library.add("IMAGE", "Two vases", "Seedream 5.5", CONN_FAL, mode="fal_api", model_id="seedream-5.5")
            outputs = library.result_directory(asset["id"])
            queued = f"https://queue.fal.run/bytedance/seedream/requests/{REQUEST}"
            handle = fal_queue.checked_handle("bytedance/seedream/v5.5/text-to-image", {
                "request_id": REQUEST, "status_url": queued + "/status",
                "response_url": queued, "cancel_url": queued + "/cancel"}).saved()
            (outputs / "job-state.json").write_text(json.dumps({"status": "downloading", "fal": handle, "task_id": REQUEST}))
            urls = {"https://v3b.fal.media/1.png": PNG, "https://v3b.fal.media/2.png": png2}

            # 1. MUST 1: Interrupt worker IMMEDIATELY AFTER the last rename (before save_image returns).
            # Manifest was published before final renames, so offline restart recovers without hitting fal.
            real_replace = fal_video.shared_replace.replace
            replaced = []

            class WorkerInterrupted(BaseException):
                pass

            def interrupt_after_last_rename(src, dst, *a, **k):
                result = real_replace(src, dst, *a, **k)
                name = Path(dst).name
                if name.startswith("image-"):
                    replaced.append(name)
                    self.assertTrue((outputs / fal_video.PUBLISHED_FILE).is_file(),
                                    "manifest must exist before final image rename")
                    if name == "image-2.png":
                        raise WorkerInterrupted("quit immediately after last rename")
                return result

            with patch.object(fal_video.shared_replace, "replace", side_effect=interrupt_after_last_rename):
                with self.assertRaises(WorkerInterrupted):
                    fal_video.save_image({"images": [{"url": u} for u in urls]}, outputs,
                                         transport=lambda u, **k: urls[u], request=REQUEST)
            self.assertEqual(replaced, ["image-1.png", "image-2.png"])
            reloaded = StudioLibrary(Path(root) / "lib")
            got = reloaded.assets[asset["id"]]
            self.assertEqual((got["status"], got["files"], got["thumbnail"], got["task_id"]),
                             ("ready", ["image-1.png", "image-2.png"], "image-1.png", REQUEST))

            # 2. Claim recovery (video_resume / another Angelo) recovers WITHOUT polling fal (revoked key).
            calls = []

            def revoked(url, *a, **k):
                calls.append(url)
                err = GenerationError("revoked")
                err.status = 401
                raise err

            stale_lib = StudioLibrary(Path(root) / "lib")
            stale_lib.assets[asset["id"]].update(status="queued", files=[], thumbnail="")
            jobs = StudioJobs(stale_lib, revoked)
            video_resume._next_resume.clear()
            video_resume.tick(stale_lib, jobs, lambda _cid: fal_binding(), lambda *a: False)
            wait_jobs(jobs)
            self.assertEqual(calls, [], "must recover from manifest without polling fal")
            self.assertEqual((stale_lib.assets[asset["id"]]["status"], stale_lib.assets[asset["id"]]["files"],
                              stale_lib.assets[asset["id"]]["thumbnail"]),
                             ("ready", ["image-1.png", "image-2.png"], "image-1.png"))

            # 3. Reverse crash window: manifest published, crash mid-rename (only image-1 installed, image-2 staged).
            mid_asset = library.add("IMAGE", "Mid crash", "Seedream 5.5", CONN_FAL, mode="fal_api", model_id="seedream-5.5")
            mid_out = library.result_directory(mid_asset["id"])
            (mid_out / "job-state.json").write_text(json.dumps({"status": "downloading", "fal": handle, "task_id": REQUEST}))
            fal_video.publish_images(mid_out, [("image-1.png", PNG), ("image-2.png", png2)], "image-1.png", REQUEST)
            (mid_out / "image-1.png").write_bytes(PNG)
            (mid_out / (".image-2.png." + "a" * 32 + ".part")).write_bytes(png2)
            studio_claims._SEEN.clear()
            self.assertIsNone(studio_claims.matches_images(mid_out, REQUEST), "never report partial ready")
            self.assertEqual(StudioLibrary(Path(root) / "lib").assets[mid_asset["id"]]["status"], "downloading")
            studio_claims.take(mid_out, {"fal": handle}, "IMAGE").close()   # Claim allowed: still pending.
            # Retry finishes cleanly and prunes stale .part.
            res = fal_video.save_image({"images": [{"url": u} for u in urls]}, mid_out,
                                       transport=lambda u, **k: urls[u], request=REQUEST)
            self.assertEqual((res["files"], res["thumbnail"]), (["image-1.png", "image-2.png"], "image-1.png"))
            self.assertFalse(any(p.name.endswith(".part") for p in mid_out.iterdir()))

            # 4. Held-out adversarial checks: tampered bytes, missing file, unreadable image after cache warm,
            # path traversal, malformed thumbnail, and Windows lock before manifest publish.
            (outputs / "image-2.png").write_bytes(b"X" * len(png2))
            studio_claims._SEEN.clear()
            self.assertEqual(StudioLibrary(Path(root) / "lib").assets[asset["id"]]["status"], "downloading")
            (outputs / "image-2.png").write_bytes(png2)
            # Missing second image of a 2-image manifest must not recover partially.
            (outputs / "image-2.png").unlink()
            studio_claims._SEEN.clear()
            self.assertIsNone(studio_claims.matches_images(outputs, REQUEST))
            (outputs / "image-2.png").write_bytes(png2)
            # SHOULD 3: Warm image cache (settle stamps), prove cache avoids rehashing, then block ONLY image-2.png.
            for fname in ("image-1.png", "image-2.png", fal_video.PUBLISHED_FILE):
                change_clock.settle(os.lstat(outputs / fname))
            studio_claims._SEEN.clear()
            self.assertIsNotNone(studio_claims.matches_images(outputs, REQUEST))
            with patch.object(studio_claims, "_hash_matches", side_effect=AssertionError("expected cache hit")):
                self.assertIsNotNone(studio_claims.matches_images(outputs, REQUEST))
            real_open = studio_claims._open
            blocked = []

            def block_only_second_image(path, stamp):
                if Path(path).name == "image-2.png":
                    blocked.append("image-2.png")
                    return None
                return real_open(path, stamp)

            with patch.object(studio_claims, "_open", side_effect=block_only_second_image):
                self.assertIsNone(studio_claims.matches_images(outputs, REQUEST))
            self.assertEqual(blocked, ["image-2.png"], "receipt and image-1 opened; only image-2 blocked")
            self.assertIsNotNone(studio_claims.matches_images(outputs, REQUEST), "transient hold never poisons cache")
            # SHOULD 1: Malformed receipts (non-string thumbnail, embedded NUL filename, deeply nested JSON)
            # never raise TypeError/ValueError/RecursionError or hide the valid asset record on reload.
            good_receipt = json.loads((outputs / fal_video.PUBLISHED_FILE).read_text())
            for bad_thumb in (["x"], {"a": 1}, 42):
                bad = dict(good_receipt, thumbnail=bad_thumb)
                (outputs / fal_video.PUBLISHED_FILE).write_text(json.dumps(bad))
                studio_claims._SEEN.clear()
                self.assertIsNone(studio_claims.matches_images(outputs, REQUEST))
                reloaded_bad = StudioLibrary(Path(root) / "lib")
                self.assertIn(asset["id"], reloaded_bad.assets, f"malformed thumbnail {bad_thumb!r} hid asset")
                self.assertEqual(reloaded_bad.assets[asset["id"]]["status"], "downloading")
            nul_manifest = json.loads(json.dumps(good_receipt))
            nul_manifest["files"][0]["file"] = "image-1\x00.png"
            nul_manifest["thumbnail"] = "image-1\x00.png"
            nul_legacy = {"request": REQUEST, "file": "image-1\x00.png", "size": len(PNG), "sha256": "a" * 64}
            deep_json = "[" * 2000 + "]" * 2000   # 4000 bytes <= _RECEIPT_MAX; deeply nested JSON.
            for label, payload in (("nul-manifest", json.dumps(nul_manifest)),
                                   ("nul-legacy", json.dumps(nul_legacy)),
                                   ("deep-json", deep_json)):
                with self.subTest(malformed=label):
                    (outputs / fal_video.PUBLISHED_FILE).write_text(payload)
                    studio_claims._SEEN.clear()
                    self.assertIsNone(studio_claims.matches_images(outputs, REQUEST))
                    reloaded_mal = StudioLibrary(Path(root) / "lib")
                    self.assertIn(asset["id"], reloaded_mal.assets, f"{label} hid asset")
                    self.assertEqual(reloaded_mal.assets[asset["id"]]["status"], "downloading")
            # Also guarantee RecursionError inside _read_receipt is caught even where CPython's C recursion limit > 4096.
            real_loads = json.loads

            def raise_recursion_on_deep(text, *a, **k):
                if text == deep_json:
                    raise RecursionError("maximum recursion depth exceeded")
                return real_loads(text, *a, **k)

            (outputs / fal_video.PUBLISHED_FILE).write_text(deep_json)
            studio_claims._SEEN.clear()
            with patch("json.loads", side_effect=raise_recursion_on_deep):
                self.assertIsNone(studio_claims.matches_images(outputs, REQUEST))
                reloaded_rec = StudioLibrary(Path(root) / "lib")
            self.assertIn(asset["id"], reloaded_rec.assets, "RecursionError in receipt hid/aborted reload")
            self.assertEqual(reloaded_rec.assets[asset["id"]]["status"], "downloading")
            # Path traversal filename in manifest is rejected.
            trav = json.loads(json.dumps(good_receipt))
            trav["files"][0]["file"] = "../escape.png"
            (outputs / fal_video.PUBLISHED_FILE).write_text(json.dumps(trav))
            studio_claims._SEEN.clear()
            self.assertIsNone(studio_claims.matches_images(outputs, REQUEST))
            # Windows PermissionError when persisting manifest pauses monitoring BEFORE installing final filenames.
            win_out = Path(root) / "win_out"
            win_out.mkdir()
            with patch.object(fal_video.shared_replace, "_WINDOWS", True), \
                    patch.object(fal_video, "publish_images", side_effect=PermissionError("locked")):
                with self.assertRaises(fal_video.MonitoringPaused):
                    fal_video.save_image({"images": [{"url": "https://v3b.fal.media/1.png"}]}, win_out,
                                         transport=lambda u, **k: PNG, request=REQUEST)
            self.assertEqual(list(win_out.iterdir()), [], "no final image or .part left when manifest publish fails")
            # Windows PermissionError refusing the SECOND final rename (after manifest publish): pauses, cleans up
            # manifest and staged .part, leaves partial set pending, and succeeds cleanly once released on retry.
            win_asset = library.add("IMAGE", "Win lock", "Seedream 5.5", CONN_FAL, mode="fal_api", model_id="seedream-5.5")
            win2_out = library.result_directory(win_asset["id"])
            (win2_out / "job-state.json").write_text(json.dumps({"status": "downloading", "fal": handle, "task_id": REQUEST}))
            refused_second = []

            def refuse_second_rename(src, dst, *a, **k):
                if Path(dst).name == "image-2.png":
                    refused_second.append(Path(dst).name)
                    raise PermissionError("locked by scanner")
                return real_replace(src, dst, *a, **k)

            with patch.object(fal_video.shared_replace, "_WINDOWS", True), \
                    patch.object(fal_video.shared_replace, "replace", side_effect=refuse_second_rename):
                with self.assertRaises(fal_video.MonitoringPaused):
                    fal_video.save_image({"images": [{"url": u} for u in urls]}, win2_out,
                                         transport=lambda u, **k: urls[u], request=REQUEST)
            self.assertEqual(refused_second, ["image-2.png"])
            self.assertFalse((win2_out / fal_video.PUBLISHED_FILE).exists(), "writer cleans up manifest on partial install")
            self.assertFalse(any(p.name.endswith(".part") for p in win2_out.iterdir()), "writer cleans up .part files")
            self.assertTrue((win2_out / "image-1.png").is_file())
            self.assertFalse((win2_out / "image-2.png").exists())
            studio_claims._SEEN.clear()
            self.assertIsNone(studio_claims.matches_images(win2_out, REQUEST))
            self.assertEqual(StudioLibrary(Path(root) / "lib").assets[win_asset["id"]]["status"], "downloading")
            studio_claims.take(win2_out, {"fal": handle}, "IMAGE").close()
            # Release the lock and retry: installs both files and recovers ready.
            retried = fal_video.save_image({"images": [{"url": u} for u in urls]}, win2_out,
                                           transport=lambda u, **k: urls[u], request=REQUEST)
            self.assertEqual((retried["files"], retried["thumbnail"]), (["image-1.png", "image-2.png"], "image-1.png"))
            self.assertFalse(any(p.name.endswith(".part") for p in win2_out.iterdir()))
            studio_claims._SEEN.clear()
            got_win = StudioLibrary(Path(root) / "lib").assets[win_asset["id"]]
            self.assertEqual((got_win["status"], got_win["files"], got_win["thumbnail"], got_win["task_id"]),
                             ("ready", ["image-1.png", "image-2.png"], "image-1.png", REQUEST))

    def test_fal_image_legacy_receipt_recovers_offline_on_upgrade(self):
        """MUST 2 (AUD-W3-03): 8a0afbf2fde single-image receipt (without kind) recovers offline; tampering fails."""
        import hashlib
        from angelo_agent import studio_claims
        from angelo_agent.studio_http import GenerationError
        png2 = PNG + b"\x00"
        with tempfile.TemporaryDirectory() as root:
            library = StudioLibrary(Path(root) / "legacy_lib")
            asset = library.add("IMAGE", "Legacy vase", "Seedream 5.5", CONN_FAL, mode="fal_api", model_id="seedream-5.5")
            outputs = library.result_directory(asset["id"])
            queued = f"https://queue.fal.run/bytedance/seedream/requests/{REQUEST}"
            handle = fal_queue.checked_handle("bytedance/seedream/v5.5/text-to-image", {
                "request_id": REQUEST, "status_url": queued + "/status",
                "response_url": queued, "cancel_url": queued + "/cancel"}).saved()
            (outputs / "job-state.json").write_text(json.dumps({"status": "downloading", "fal": handle, "task_id": REQUEST}))
            (outputs / "image-1.png").write_bytes(PNG)
            # Exact 8a0afbf2fde fal_video.publish() format: request, file, size, sha256 (no kind/files/thumbnail).
            legacy_receipt = {"request": REQUEST, "file": "image-1.png", "size": len(PNG),
                              "sha256": hashlib.sha256(PNG).hexdigest()}
            (outputs / fal_video.PUBLISHED_FILE).write_text(json.dumps(legacy_receipt))
            studio_claims._SEEN.clear()
            reloaded = StudioLibrary(Path(root) / "legacy_lib")
            got = reloaded.assets[asset["id"]]
            self.assertEqual((got["status"], got["files"], got["thumbnail"], got["task_id"]),
                             ("ready", ["image-1.png"], "image-1.png", REQUEST))
            # Offline resume tick with a revoked key recovers without contacting fal.
            calls = []

            def revoked(url, *a, **k):
                calls.append(url)
                err = GenerationError("revoked")
                err.status = 401
                raise err

            stale = StudioLibrary(Path(root) / "legacy_lib")
            stale.assets[asset["id"]].update(status="downloading", files=[], thumbnail="")
            jobs = StudioJobs(stale, revoked)
            video_resume._next_resume.clear()
            video_resume.tick(stale, jobs, lambda _cid: fal_binding(), lambda *a: False)
            wait_jobs(jobs)
            self.assertEqual(calls, [], "legacy receipt must recover offline without contacting fal")
            self.assertEqual((stale.assets[asset["id"]]["status"], stale.assets[asset["id"]]["files"],
                              stale.assets[asset["id"]]["thumbnail"]),
                             ("ready", ["image-1.png"], "image-1.png"))
            # Older multi-image directory with legacy receipt recovers ONLY the single image the receipt proves.
            (outputs / "image-2.png").write_bytes(png2)
            studio_claims._SEEN.clear()
            self.assertEqual(studio_claims.matches_images(outputs, REQUEST), (REQUEST, ["image-1.png"], "image-1.png"))
            # Held-out tampered / mismatched-digest / wrong-extension legacy receipts are rejected.
            for bad in (dict(legacy_receipt, sha256="0" * 64), dict(legacy_receipt, file="video.mp4"),
                        dict(legacy_receipt, request="00000000-0000-0000-0000-000000000000")):
                (outputs / fal_video.PUBLISHED_FILE).write_text(json.dumps(bad))
                studio_claims._SEEN.clear()
                self.assertIsNone(studio_claims.matches_images(outputs, REQUEST))
                self.assertEqual(StudioLibrary(Path(root) / "legacy_lib").assets[asset["id"]]["status"], "downloading")
            # Tampered image bytes with intact legacy receipt are also rejected.
            (outputs / fal_video.PUBLISHED_FILE).write_text(json.dumps(legacy_receipt))
            (outputs / "image-1.png").write_bytes(b"X" * len(PNG))
            studio_claims._SEEN.clear()
            self.assertIsNone(studio_claims.matches_images(outputs, REQUEST))
            self.assertEqual(StudioLibrary(Path(root) / "legacy_lib").assets[asset["id"]]["status"], "downloading")

    def test_fal_workers_enforce_combined_20mib_reference_budget_before_upload(self):
        """Aggregate 20 MiB reference budget + cancellation across fal image/3D/video workers."""
        import threading
        big_png = PNG + b"\x00" * (11 * 1024 * 1024)   # 11 MiB each -> 22 MiB combined (> 20 MiB).
        with tempfile.TemporaryDirectory() as root:
            p1, p2 = Path(root) / "a.png", Path(root) / "b.png"
            p1.write_bytes(big_png)
            p2.write_bytes(big_png)
            uploads = []
            cancel = threading.Event()
            with self.assertRaises(studio_generation.GenerationError):
                fal_video.generate_image(fal_binding(), "seedream-5.5", "A cube", {},
                                         [{"path": str(p1)}, {"path": str(p2)}], Path(root), lambda _d: None, cancel,
                                         transport=lambda url, **k: uploads.append(url))
            self.assertEqual(uploads, [], "must refuse over-budget references before any upload")
            with self.assertRaises(studio_generation.GenerationError):
                fal_video.generate_3d(fal_binding(), "meshy-7.1", {}, [{"path": str(p1)}, {"path": str(p2)}],
                                      Path(root), lambda _d: None, cancel,
                                      transport=lambda url, **k: uploads.append(url))
            self.assertEqual(uploads, [])
            # SHOULD 3: Over-budget fal video keyframe pair (first + last) must refuse with zero uploads.
            video_opts = {"duration": 5, "resolution": "720p", "aspect": "16:9", "audio": False}
            with self.assertRaises(studio_generation.GenerationError):
                fal_video.generate(fal_binding(), "seedance-2.0", "A cube", video_opts,
                                   {"first": {"path": str(p1)}, "last": {"path": str(p2)}},
                                   Path(root), lambda _d: None, cancel,
                                   transport=lambda url, **k: uploads.append(url))
            self.assertEqual(uploads, [], "must refuse over-budget video keyframes before any upload")
            # Cancellation between reference reads stops before loading remaining references or uploading.
            seen_urls = []
            cancel_mid = threading.Event()

            def cancel_after_first(url, **k):
                seen_urls.append(url)
                cancel_mid.set()
                return PNG

            with self.assertRaises(studio_generation.GenerationCancelled):
                studio_generation.load_references(
                    [{"url": "https://example.org/1.png"}, {"url": "https://example.org/2.png"}],
                    transport=cancel_after_first, cancel=cancel_mid)
            self.assertEqual(seen_urls, ["https://example.org/1.png"])


class SeedanceVideoTests(unittest.TestCase):
    def test_byteplus_seedance_2_5_flash(self):
        model = "dreamina-seedance-2-5-flash-261115"
        self.assertIn(model, byteplus_models.MODELS)
        for mode in ("seedream_api", "seedream_team"):
            self.assertEqual(model_kind(mode, model), "VIDEO")
            self.assertAlmostEqual(flow_prices.rate(mode, model, "480p"), 0.068, places=4)
            self.assertAlmostEqual(flow_prices.rate(mode, model, "720p"), 0.1512, places=4)
            self.assertIsNone(flow_prices.rate(mode, model, "1080p"))
            self.assertAlmostEqual(flow_prices.estimate(mode, model, {"resolution": "480p", "duration": 5}), 0.3402, places=4)
            self.assertAlmostEqual(flow_prices.estimate(mode, model, {"resolution": "720p", "duration": 5}), 0.756, places=4)
        spec = fal_models.spec(model)
        self.assertEqual((spec["resolutions"], (spec["durations"][0], spec["durations"][-1]),
                          spec["references"][1], spec.get("reference_videos")),
                         (("480p", "720p"), (4, 30), 30, None))
        route, body = byteplus_video.validate(model, "Ocean waves", {"resolution": "720p", "duration": 10, "aspect": "16:9", "audio": True}, {})
        self.assertEqual((route, body["model"], body["resolution"], body["duration"]),
                         ("byteplus", model, "720p", 10))

    def test_fal_seedance_2_5_flash_and_2_0_mini_and_2_5_4k(self):
        self.assertEqual(fal_models.SCHEMAS_READ, "2026-12-22")
        self.assertIn("4k", fal_models.MODELS["seedance-2.5"]["resolutions"])
        self.assertEqual(flow_prices.rate("fal_api", "seedance-2.5", "4k"), 1.84)
        self.assertEqual(flow_prices.estimate("fal_team", "seedance-2.5", {"resolution": "4k", "duration": 5}), 9.20)
        # Seedance 2.5 Flash
        for mode in ("fal_api", "fal_team"):
            self.assertEqual(flow_prices.rate(mode, "seedance-2.5-flash", "480p"), 0.1345)
            self.assertEqual(flow_prices.rate(mode, "seedance-2.5-flash", "720p"), 0.3024)
            self.assertEqual(flow_prices.estimate(mode, "seedance-2.5-flash",
                                                  {"resolution": "720p", "duration": 5, "reference_video_seconds": 5}),
                             round(0.3024 * 0.614 * 10, 4))
        ep, body = fal_models.request("seedance-2.5-flash", "", {"resolution": "720p", "duration": 20}, first=URL)
        self.assertEqual((ep, body["duration"]), ("bytedance/seedance-2.5/flash/image-to-video", "20"))
        # Seedance 2.0 Mini
        for mode in ("fal_api", "fal_team"):
            self.assertEqual(flow_prices.rate(mode, "seedance-2.0-mini", "480p"), 0.0721)
            self.assertEqual(flow_prices.rate(mode, "seedance-2.0-mini", "720p"), 0.1547)
            self.assertEqual(flow_prices.estimate(mode, "seedance-2.0-mini",
                                                  {"resolution": "720p", "duration": 5, "reference_video_seconds": 5}),
                             round(0.1547 * 0.6 * 10, 4))
        with self.assertRaises(ValueError):
            fal_models.request("seedance-2.0-mini", "", {"duration": 5}, first=URL)   # Prompt required
        with self.assertRaises(ValueError):
            fal_models.request("seedance-2.0-mini", "x", {"duration": 16})   # Max 15s

    def test_seedance_2_6_and_2_6_flash_on_byteplus_and_fal(self):
        # BytePlus direct + team
        for mode in ("seedream_api", "seedream_team"):
            self.assertAlmostEqual(flow_prices.rate(mode, "dreamina-seedance-2-6-261215", "720p"), 0.2527, 4)
            self.assertAlmostEqual(flow_prices.rate(mode, "dreamina-seedance-2-6-261215", "1080p"), 0.6221, 4)
            self.assertAlmostEqual(flow_prices.rate(mode, "dreamina-seedance-2-6-261215", "4k"), 1.0109, 4)
            self.assertAlmostEqual(flow_prices.rate(mode, "dreamina-seedance-2-6-flash-261215", "720p"), 0.1015, 4)
            self.assertAlmostEqual(flow_prices.rate(mode, "dreamina-seedance-2-6-flash-261215", "1080p"), 0.2041, 4)
        # fal personal + team
        for mode in ("fal_api", "fal_team"):
            self.assertEqual(flow_prices.rate(mode, "seedance-2.6", "720p"), 0.5054)
            self.assertEqual(flow_prices.rate(mode, "seedance-2.6", "1080p"), 1.2442)
            self.assertEqual(flow_prices.rate(mode, "seedance-2.6", "4k"), 2.0218)
            self.assertIsNone(flow_prices.rate(mode, "seedance-2.6", "480p"))
            self.assertEqual(flow_prices.rate(mode, "seedance-2.6-flash", "720p"), 0.203)
            self.assertEqual(flow_prices.rate(mode, "seedance-2.6-flash", "1080p"), 0.4082)
            self.assertIsNone(flow_prices.rate(mode, "seedance-2.6-flash", "480p"))
            self.assertIsNone(flow_prices.rate(mode, "seedance-2.6-flash", "4k"))
            self.assertEqual(flow_prices.as_of(mode, "seedance-2.6"), "2026-12-22")
            self.assertEqual(flow_prices.as_of(mode, "seedance-2.6-flash"), "2026-12-22")
        ep, body = fal_models.request("seedance-2.6", "", {"resolution": "4k", "duration": 30}, first=URL)
        self.assertEqual((ep, body["resolution"], body["duration"]), ("bytedance/seedance-2.6/image-to-video", "4k", "30"))
        ep_f, body_f = fal_models.request("seedance-2.6-flash", "", {"resolution": "1080p", "duration": 15}, first=URL)
        self.assertEqual((ep_f, body_f["resolution"], body_f["duration"]),
                         ("bytedance/seedance-2.6/flash/image-to-video", "1080p", "15"))
        for mid in ("seedance-2.6", "seedance-2.6-flash"):
            with self.assertRaises(ValueError):
                fal_models.request(mid, "Shot", {"resolution": "480p", "duration": 5})
        with self.assertRaises(ValueError):
            fal_models.request("seedance-2.6-flash", "Shot", {"resolution": "4k", "duration": 5})

    def test_fal_happy_wan_and_prime_capabilities_and_pricing(self):
        for model, prefix, rates, ref_720_5_5 in (
            ("happy-wan", "alibaba/happy-wan", {"480p": 0.05, "720p": 0.10, "1080p": 0.20}, 1.00),
            ("happy-wan-prime", "alibaba/happy-wan/prime", {"480p": 0.068, "720p": 0.14, "1080p": 0.28}, 1.12),
        ):
            for mode in ("fal_api", "fal_team"):
                for res, usd in rates.items():
                    self.assertEqual(flow_prices.rate(mode, model, res), usd)
                self.assertAlmostEqual(
                    flow_prices.estimate(mode, model, {"resolution": "720p", "duration": 5, "reference_video_seconds": 5}),
                    ref_720_5_5, places=4,
                )
            ep, body = fal_models.request(model, "Lanterns sway in the breeze",
                                          {"resolution": "1080p", "duration": 45, "aspect": "21:9", "audio": True})
            self.assertEqual((ep, body["duration"], body["aspect_ratio"], body["audio"]),
                             (prefix + "/text-to-video", 45, "21:9", True))
            ep_i, body_i = fal_models.request(model, "Camera glides forward", {"duration": 12}, first=URL, last=URL)
            self.assertEqual((ep_i, body_i["start_image_url"], body_i["end_image_url"]),
                             (prefix + "/image-to-video", URL, URL))
            for kwargs in ({}, {"first": URL}, {"references": [URL]}):
                with self.assertRaises(ValueError):
                    fal_models.request(model, "", {"duration": 5}, **kwargs)   # Prompt required in all 3 modes
            for bad_duration in (1, 46):
                with self.assertRaises(ValueError):
                    fal_models.request(model, "x", {"duration": bad_duration})
            handle = fal_queue.checked_handle(prefix + "/text-to-video", {
                "request_id": "019a1b2c-3d4e-7f80-9a1b-2c3d4e5f6a7b",
                "status_url": "https://queue.fal.run/alibaba/happy-wan/requests/019a1b2c-3d4e-7f80-9a1b-2c3d4e5f6a7b/status",
                "response_url": "https://queue.fal.run/alibaba/happy-wan/requests/019a1b2c-3d4e-7f80-9a1b-2c3d4e5f6a7b",
                "cancel_url": "https://queue.fal.run/alibaba/happy-wan/requests/019a1b2c-3d4e-7f80-9a1b-2c3d4e5f6a7b/cancel",
            })
            self.assertEqual(handle.endpoint, prefix + "/text-to-video")


class ThreeDModelsAndBalanceTests(unittest.TestCase):
    def test_meshy_7_1_promoted_to_default_and_legacy_kept(self):
        for mode in ("meshy_api", "meshy_team"):
            models = SPECS[mode]["models"]
            self.assertEqual([m["id"] for m in models], ["meshy-7.1", "meshy-t3-preview", "meshy-7"])
            self.assertTrue(models[0]["default"])
            self.assertFalse(models[1]["default"])
            self.assertFalse(models[2]["default"])

    def test_tripo_usd_balance_and_legacy_fallback(self):
        usd_str = check_connection("tripo_api", "tcli_test", lambda r: {"code": 0, "data": {"balance_amount": "24.50", "currency": "USD"}})
        self.assertEqual((usd_str.verified, usd_str.balance, usd_str.currency), (True, 24.5, "USD"))
        usd_num = check_connection("tripo_api", "tcli_test", lambda r: {"code": 0, "data": {"balance_amount": 12.75, "currency": "usd"}})
        self.assertEqual((usd_num.verified, usd_num.balance, usd_num.currency), (True, 12.75, "USD"))
        legacy = check_connection("tripo_api", "tcli_test", lambda r: {"code": 0, "data": {"balance": 100}})
        self.assertEqual((legacy.verified, legacy.balance, legacy.currency), (True, 100.0, ""))
        for bad in (True, -1, "nan", "abc", float("inf"), ""):
            with self.subTest(bad=bad), self.assertRaises(ConnectionCheckError):
                check_connection("tripo_api", "tcli_test", lambda r: {"code": 0, "data": {"balance_amount": bad, "currency": "USD"}})
        # UI fact formatting
        ui = SimpleNamespace(
            connection_ready=lambda rec: True,
            connection_status=lambda rec: "API key verified",
            _memory_keys={},
            _api_connections=SimpleNamespace(results={"c1": usd_str, "c2": legacy}),
        )
        with patch("angelo_agent.saved_keys_ui.storage_label", return_value=""):
            row_usd = providers_page_model._connection_row(ui, {"id": "c1", "name": "Tripo", "provider": "TRIPO", "mode": "tripo_api", "method": "API_KEY"}, "GENAI")
            row_leg = providers_page_model._connection_row(ui, {"id": "c2", "name": "Tripo", "provider": "TRIPO", "mode": "tripo_api", "method": "API_KEY"}, "GENAI")
        self.assertIn("$24.50 available", [f[1] for f in row_usd["facts"]])
        self.assertIn("100 credits available", [f[1] for f in row_leg["facts"]])

    def test_new_fal_3d_models_satisfy_schemas_and_keep_existing(self):
        self.assertTrue({"trellis-2", "hunyuan-3d-3.6", "tripo-p2", "tripo-h3.1", "meshy-7.1", "meshy-t2.5"} <= set(fal_3d.MODELS))
        cases = (
            ("tripo-p2", (0, 1), (48, 50000)),
            ("tripo-h3.1", (0, 1, 2, 4), (1000, 2000000)),
            ("meshy-7.1", (0, 1, 3, 4), (100, 300000)),
            ("meshy-t2.5", (0, 1), (100, 30000)),
        )
        for model, counts, polys in cases:
            for count in counts:
                for poly in polys:
                    for tex in (False, True):
                        with self.subTest(model=model, count=count, poly=poly, tex=tex):
                            endpoint, body = fal_3d.request(model, {"polycount": poly, "texture": tex}, [URL] * count, "A lantern")
                            self.assertTrue(fal_queue.admitted(endpoint))
                            self.assertIn(endpoint, SCHEMAS)
                            schema = SCHEMAS[endpoint]
                            self.assertFalse(set(schema["required"]) - set(body))
                            for key, value in body.items():
                                self.assertIn(key, schema["properties"], key)
                                self.assertTrue(satisfies(value, schema["properties"][key]), (key, value))
                            if model in {"tripo-p2", "tripo-h3.1"} and not tex:
                                self.assertEqual((body["texture"], body["pbr"]), (False, False))
                            if model in {"meshy-7.1", "meshy-t2.5"}:
                                if count == 0:
                                    self.assertEqual(body["mode"], "full" if tex else "preview")
                                    self.assertNotIn("should_texture", body)
                                else:
                                    self.assertEqual(body["should_texture"], tex)
                                    self.assertNotIn("mode", body)
                                if model == "meshy-t2.5":
                                    self.assertNotIn("topology", body)
                                    self.assertNotIn("should_remesh", body)
        # Refusals
        with self.assertRaises(ValueError):
            fal_3d.validate("tripo-p2", {"polycount": 50001}, [], "chair")
        with self.assertRaises(ValueError):
            fal_3d.validate("meshy-t2.5", {"polycount": 30001}, [], "chair")
        with self.assertRaises(ValueError):
            fal_3d.validate("meshy-7.1", {}, [], "x" * 601)
        with self.assertRaises(ValueError):
            fal_3d.validate("tripo-p2", {}, [URL, URL])

    def test_fal_3d_output_extraction_and_job_end_to_end(self):
        self.assertEqual(fal_queue.output_model({"model_glb": {"url": "https://v3b.fal.media/a.glb"}}), "https://v3b.fal.media/a.glb")
        self.assertEqual(fal_queue.output_model({"model_mesh": {"url": "https://v3b.fal.media/b.glb"}}), "https://v3b.fal.media/b.glb")
        self.assertEqual(fal_queue.output_model({"model_urls": {"glb": {"url": "https://v3b.fal.media/c.glb"}}}), "https://v3b.fal.media/c.glb")
        self.assertEqual(fal_queue.output_model({"model_urls": {"glb": "https://v3b.fal.media/d.glb"}}), "https://v3b.fal.media/d.glb")
        with self.assertRaises(Exception):
            fal_queue.output_model({})
        # End-to-end tripo-p2 job returning model_mesh.url
        with tempfile.TemporaryDirectory() as root:
            queued = f"https://queue.fal.run/tripo3d/p2/requests/{REQUEST}"

            def transport(url, body=None, headers=None, service=False, method=None, accept=(200, 201), limit=None, timeout=None):
                if url.endswith("/status"):
                    return json.dumps({"status": "COMPLETED", "request_id": REQUEST}).encode()
                if url == queued:
                    return json.dumps({"model_mesh": {"url": "https://v3b.fal.media/out.glb"}}).encode()
                if url == "https://v3b.fal.media/out.glb":
                    return GLB
                if url == "https://queue.fal.run/tripo3d/p2/text-to-3d":
                    return json.dumps({"request_id": REQUEST, "status": "IN_QUEUE",
                                       "status_url": queued + "/status", "response_url": queued,
                                       "cancel_url": queued + "/cancel"}).encode()
                raise AssertionError("unexpected " + url)

            library = StudioLibrary(Path(root) / "lib")
            jobs = StudioJobs(library, transport)
            asset = library.add("3D", "A chair", "Tripo P2", CONN_FAL, mode="fal_api", model_id="tripo-p2")
            with patch.object(fal_video, "POLL_SECONDS", 0):
                jobs.start(asset, fal_binding(), {"polycount": 10000, "texture": False}, [])
                wait_jobs(jobs)
            done = library.assets[asset["id"]]
            self.assertEqual((done["status"], done["files"]), ("ready", ["model.glb"]))
            self.assertEqual(library.checked_file(done, "model.glb").read_bytes(), GLB)

    def test_fal_3d_pricing_and_meshy_route_disambiguation(self):
        for mode in ("fal_api", "fal_team"):
            self.assertEqual(flow_prices.estimate(mode, "tripo-p2", {"texture": False}, 0), 1.00)
            self.assertEqual(flow_prices.estimate(mode, "tripo-p2", {"texture": True}, 1), 1.10)
            self.assertEqual(flow_prices.estimate(mode, "tripo-h3.1", {"texture": False}, 0), 0.10)
            self.assertEqual(flow_prices.estimate(mode, "tripo-h3.1", {"texture": True}, 0), 0.20)
            self.assertEqual(flow_prices.estimate(mode, "tripo-h3.1", {"texture": False}, 3), 0.20)
            self.assertEqual(flow_prices.estimate(mode, "tripo-h3.1", {"texture": True}, 4), 0.30)
            self.assertEqual(flow_prices.estimate(mode, "meshy-7.1", {"texture": False}, 0), 0.80)
            self.assertEqual(flow_prices.estimate(mode, "meshy-7.1", {"texture": True}, 2), 1.20)
            self.assertEqual(flow_prices.estimate(mode, "meshy-t2.5", {"texture": False}, 0), 0.20)
            self.assertEqual(flow_prices.estimate(mode, "meshy-t2.5", {"texture": True}, 1), 0.60)
        # Explicit mode disambiguates meshy-7.1 price; omitted mode returns None (AUD-W3-02a).
        self.assertEqual(flow_prices.price({"model": "meshy-7.1", "mode": "fal_api", "options": {"texture": True}}), 1.20)
        self.assertEqual(flow_prices.price({"model": "meshy-7.1", "mode": "meshy_api", "options": {"texture": True}}), 0.60)
        self.assertIsNone(flow_prices.price({"model": "meshy-7.1", "options": {"texture": True}}))
        self.assertIsNone(media_disclosure.mode_of("meshy-7.1"))
        args = {"connection_id": CONN_FAL, "model": "meshy-7.1", "prompt": "A chair", "options": {"texture": True}, "references": []}
        fal_card = studio_approvals.message("angelo_studio_generate", args, "My fal · Meshy 7.1 · fal · API billing · ≈ $1.20")
        meshy_card = studio_approvals.message("angelo_studio_generate", args, "My Meshy · Meshy 7.1 · Meshy · API billing · ≈ $0.60")
        self.assertNotIn("Two billable stages", fal_card["body"])
        self.assertIn("Billed to this fal account", fal_card["warning"])
        self.assertIn("Two billable stages", meshy_card["body"])
        self.assertIn("Billed to this Meshy account", meshy_card["warning"])
        # SHOULD 2: Adversarial account names putting a competing provider in a LATER segment (index >= 2)
        # + team tag: verify BOTH transfer and billing copy through controller executors and worker->lead mirror!
        from angelo_agent import (approval_review, pending_delivery, review_again,
                                  worker_chat_events, worker_consent, worker_mirror_events)
        with tempfile.TemporaryDirectory() as root:
            library = StudioLibrary(Path(root) / "lib")
            conn_meshy = "33333333-3333-4333-8333-333333333333"
            records = [
                {"id": CONN_FAL, "name": "My · Work · Meshy · Angelo team", "mode": "fal_api"},
                {"id": conn_meshy, "name": "Studio · Work · fal", "mode": "meshy_team"},
            ]
            health = {
                CONN_FAL: CheckResult("verified", "ok", True, list(SPECS["fal_api"]["models"])),
                conn_meshy: CheckResult("verified", "ok", True, list(SPECS["meshy_team"]["models"])),
            }
            catalog = lambda: [m for k in ("IMAGE", "3D", "VIDEO") for m in model_options(k, records, health) if m["connection"]]
            ref = Path(root) / "ref.png"
            ref.write_bytes(PNG)
            bind_map = {
                CONN_FAL: fal_binding(team=False),
                conn_meshy: GenerationBinding(conn_meshy, "meshy_team", ("meshy-7.1",), True, "",
                                              "https://gateway.example/v1/meshy",
                                              type("T", (), {"access_token": lambda s, *a, **k: "t", "redact": lambda s, x: x})(), "org"),
            }
            agent = StudioAgent(library, StudioJobs(library), catalog, bind_map.__getitem__, None, None, lambda a: {"label": "e"})
            # Controller executor wrapper exposing usage_label (matching BlenderExecutor's controller seam).
            ctrl_exec = SimpleNamespace(usage_label=agent.usage_label)
            fal_args = {"connection_id": CONN_FAL, "model": "meshy-7.1", "prompt": "A chair",
                        "options": {"texture": True}, "references": [{"source": "URL", "id": URL}]}
            pre = agent.precondition("angelo_studio_generate", fal_args)
            for executor in (agent, ctrl_exec):
                call = pending_delivery.ToolCall(id="c-fal", name="angelo_studio_generate", arguments=fal_args,
                                                 document=None, approval=True)
                call.precondition = pre
                review_again.label_usage(call, executor)
                text = approval_review.preview_text(call)
                self.assertIn("Uploads 1 image to fal (an unlisted link).", text)
                self.assertIn("Billed to this fal account by fal", text)
                self.assertNotIn("Meshy inside the request", text)
                self.assertNotIn("Uses your team's", text)
            # Worker -> lead mirror pipeline (pending_calls -> worker_mirror_events -> approval_review).
            import threading
            worker_ctrl = SimpleNamespace(lock=threading.Lock(), pending={"c-fal": call}, redact=str)
            mirror_ctrl = SimpleNamespace(pending={}, reviewed_calls=set(), document=None, state={"id": "s1"})
            entries = worker_chat_events.pending_calls(worker_ctrl, worker_consent)
            mirrored = worker_mirror_events.pending_calls(mirror_ctrl, entries)["c-fal"]
            self.assertIsNone(mirrored.usage_route)
            m_text = approval_review.preview_text(mirrored)
            self.assertIn("Uploads 1 image to fal (an unlisted link).", m_text)
            self.assertIn("Billed to this fal account by fal", m_text)
            self.assertNotIn("Meshy inside the request", m_text)
            self.assertNotIn("Uses your team's", m_text)
            # Held-out reverse: direct Meshy team named "Studio · Work · fal" (transfer + billing, controller & mirror).
            meshy_ref_args = {"connection_id": conn_meshy, "model": "meshy-7.1", "prompt": "A chair",
                              "options": {"texture": True}, "references": [{"source": "URL", "id": URL}]}
            m_call = pending_delivery.ToolCall(id="c-meshy", name="angelo_studio_generate", arguments=meshy_ref_args,
                                               document=None, approval=True)
            m_call.precondition = agent.precondition("angelo_studio_generate", meshy_ref_args)
            review_again.label_usage(m_call, ctrl_exec)
            meshy_text = approval_review.preview_text(m_call)
            self.assertIn("Sends 1 image to Meshy inside the request", meshy_text)
            self.assertIn("Uses your team's Meshy key through Angelo.", meshy_text)
            self.assertNotIn("Uploads 1 image to fal", meshy_text)
            self.assertNotIn("Billed to this fal account", meshy_text)
            m_entries = worker_chat_events.pending_calls(
                SimpleNamespace(lock=threading.Lock(), pending={"c-meshy": m_call}, redact=str), worker_consent)
            m_mirrored = worker_mirror_events.pending_calls(mirror_ctrl, m_entries)["c-meshy"]
            mm_text = approval_review.preview_text(m_mirrored)
            self.assertIn("Sends 1 image to Meshy inside the request", mm_text)
            self.assertIn("Uses your team's Meshy key through Angelo.", mm_text)
            # Text-only Meshy team still discloses two billable stages.
            meshy_text_args = {"connection_id": conn_meshy, "model": "meshy-7.1", "prompt": "A chair",
                               "options": {"texture": True}, "references": []}
            t_call = pending_delivery.ToolCall(id="c-meshy-t", name="angelo_studio_generate", arguments=meshy_text_args,
                                               document=None)
            t_call.precondition = agent.precondition("angelo_studio_generate", meshy_text_args)
            review_again.label_usage(t_call, agent)
            t_text = approval_review.preview_text(t_call)
            self.assertIn("Uses your team's Meshy key through Angelo.", t_text)
            self.assertIn("Two billable stages", t_text)


class CanonicalModelRoutesTests(unittest.TestCase):
    def test_all_canonical_families_match_registry(self):
        expected = {
            "bytedance/seedream-5.5", "bytedance/seedream-5.0-pro", "bytedance/seedream-5.0-flash",
            "bytedance/seedance-2.6", "bytedance/seedance-2.6-flash",
            "bytedance/seedance-2.5", "bytedance/seedance-2.5-flash", "bytedance/seedance-2.0",
            "bytedance/seedance-2.0-fast", "bytedance/seedance-2.0-mini",
            "alibaba/happy-wan", "alibaba/happy-wan-prime",
            "kling/4.5-preview",
            "tripo/p2", "tripo/3.1", "meshy/7.1",
        }
        self.assertEqual(set(model_routes.CANONICAL_MODELS), expected)
        for fid, family in model_routes.CANONICAL_MODELS.items():
            for mode, model_id in family["routes"].items():
                with self.subTest(family=fid, mode=mode, model=model_id):
                    self.assertIn(mode, SPECS)
                    self.assertIn(model_id, {m["id"] for m in SPECS[mode]["models"]})
                    self.assertEqual(model_kind(mode, model_id), family["kind"])
                    self.assertEqual(model_routes.canonical_id(mode, model_id), fid)
        # Never infer across mismatched mode (iron billing rule)
        self.assertIsNone(model_routes.canonical_id("seedream_api", "seedream-5.5"))
        self.assertIsNone(model_routes.canonical_id("fal_api", "dola-seedream-5-5-261028"))
        self.assertIsNone(model_routes.canonical_id("tripo_api", "tripo-p2"))

    def test_routes_for_badges_and_side_by_side_prices(self):
        all_routes = model_routes.routes_for("bytedance/seedream-5.5")
        self.assertEqual([r.route_label for r in all_routes],
                         ["BytePlus · direct", "BytePlus · Team", "fal", "fal · Team"])
        self.assertEqual([r.estimated_price for r in all_routes], [0.035, 0.035, 0.0525, 0.0525])
        # Filtered by available connections (personal BytePlus + Team fal)
        available = [{"id": "c-bp", "mode": "seedream_api"}, {"id": "c-fal-t", "mode": "fal_team"}]
        filtered = model_routes.routes_for("bytedance/seedance-2.5-flash", available)
        self.assertEqual([(r.connection_id, r.mode, r.model, r.route_label) for r in filtered], [
            ("c-bp", "seedream_api", "dreamina-seedance-2-5-flash-261115", "BytePlus · direct"),
            ("c-fal-t", "fal_team", "seedance-2.5-flash", "fal · Team"),
        ])
        self.assertTrue(all(r.estimated_price is not None and r.estimated_price > 0 for r in filtered))

    def test_resolve_portable_model_remaps_and_refuses_unsupported_capabilities(self):
        # Valid cross-route remaps (personal & team)
        self.assertEqual(model_routes.resolve_portable_model("seedream_api", "seedance-2.5-flash", options={"resolution": "720p", "duration": 10}),
                         "dreamina-seedance-2-5-flash-261115")
        self.assertEqual(model_routes.resolve_portable_model("seedream_api", "seedance-2.6", options={"resolution": "4k", "duration": 10}),
                         "dreamina-seedance-2-6-261215")
        self.assertEqual(model_routes.resolve_portable_model("fal_team", "dreamina-seedance-2-6-261215", options={"resolution": "4k", "duration": 10}, reference_videos=1),
                         "seedance-2.6")
        self.assertEqual(model_routes.resolve_portable_model("seedream_api", "seedance-2.6-flash", options={"resolution": "1080p", "duration": 10}),
                         "dreamina-seedance-2-6-flash-261215")
        self.assertEqual(model_routes.resolve_portable_model("fal_api", "dreamina-seedance-2-6-flash-261215", options={"resolution": "1080p", "duration": 10}, reference_videos=1),
                         "seedance-2.6-flash")
        self.assertEqual(model_routes.resolve_portable_model("fal_team", "dreamina-seedance-2-5-flash-261115", reference_videos=1),
                         "seedance-2.5-flash")
        self.assertIn("Up to 1 reference video", model_routes.capability_notes("fal_api", "seedance-2.5-flash"))
        self.assertEqual(model_routes.resolve_portable_model("fal_api", "dola-seedream-5-5-261028", options={"resolution": "4K"}),
                         "seedream-5.5")
        self.assertEqual(model_routes.resolve_portable_model("seedream_team", "bytedance/seedream-5.5", options={"resolution": "1K"}),
                         "dola-seedream-5-5-261028")
        self.assertEqual(model_routes.resolve_portable_model("seedream_api", "seedream-5.0-pro", options={"resolution": "1K"}),
                         "dola-seedream-5-0-pro-260628")
        self.assertEqual(model_routes.resolve_portable_model("fal_api", "v3.1-20260211", references=3), "tripo-h3.1")
        self.assertEqual(model_routes.resolve_portable_model("tripo_team", "tripo-h3.1", references=1), "v3.1-20260211")
        self.assertEqual(model_routes.resolve_portable_model("fal_team", "meshy-7.1", source_mode="meshy_api", references=2), "meshy-7.1")
        self.assertEqual(model_routes.resolve_portable_model("fal_team", "trellis-2", source_mode="fal_api", references=1), "trellis-2")

        # Explicit capability refusals — NEVER silently drop inputs or options!
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("fal_team", "dreamina-seedance-2-5-flash-261115", reference_videos=2)
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("seedream_api", "seedance-2.5-flash", reference_videos=1)
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("seedream_team", "bytedance/seedance-2.5", options={"resolution": "4k"})
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("seedream_api", "seedream-5.5", options={"background": "transparent"})
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("fal_api", "dola-seedream-5-5-261028", options={"size": "4096x4096"})
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("fal_api", "dola-seedream-5-5-261028", options={"size": "9216x768"})
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("seedream_api", "seedream-5.0-pro", options={"resolution": "4K"})
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("fal_api", "dola-seedream-5-0-pro-260628", options={"resolution": "4K"})
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("tripo_api", "tripo-h3.1", references=3)
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("meshy_api", "meshy-7.1", source_mode="fal_api", references=3)
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("fal_api", "P2-20260801", options={"polycount": 100000})
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("fal_api", "seedream-5.5", source_mode="seedream_api")
        with self.assertRaises(ValueError):
            model_routes.resolve_portable_model("meshy_api", "tripo/p2")

    def test_catalog_and_picker_expose_route_badges_and_prices(self):
        with tempfile.TemporaryDirectory() as root:
            library = StudioLibrary(Path(root) / "lib")
            records = [
                {"id": CONN_BP, "name": "Studio BP", "mode": "seedream_api"},
                {"id": CONN_FAL, "name": "Studio fal", "mode": "fal_team"},
            ]
            health = {
                CONN_BP: CheckResult("configured", "ok", False, list(SPECS["seedream_api"]["models"])),
                CONN_FAL: CheckResult("verified", "ok", True, list(SPECS["fal_team"]["models"])),
            }
            catalog = lambda: [m for k in ("IMAGE", "3D", "VIDEO") for m in model_options(k, records, health) if m["connection"]]
            agent = StudioAgent(library, StudioJobs(library), catalog, lambda c: None, None, None, lambda a: {"label": "e"})
            listed = agent.execute("angelo_studio_catalog", {})["models"]
            bp_s55 = next(m for m in listed if m["connection"] == CONN_BP and m["id"] == "dola-seedream-5-5-261028")
            fal_s55 = next(m for m in listed if m["connection"] == CONN_FAL and m["id"] == "seedream-5.5")
            self.assertEqual((bp_s55["canonical_id"], bp_s55["route_label"]), ("bytedance/seedream-5.5", "BytePlus · direct"))
            self.assertEqual((fal_s55["canonical_id"], fal_s55["route_label"]), ("bytedance/seedream-5.5", "fal · Team"))
            state = {"kind": "IMAGE", "aspect": "1:1", "resolution": "2K", "references": []}
            self.assertEqual(model_routes.picker_description(bp_s55, state), "BytePlus · direct · ≈ $0.04 · Studio BP")
            self.assertEqual(model_routes.picker_description(fal_s55, state), "fal · Team · ≈ $0.05 · Studio fal")

    def test_flow_plan_propagates_mode_for_multi_route_meshy_pricing(self):
        flow = {
            "format": "angelo.flow/1",
            "nodes": [{"id": "Mesh", "type": "GENERATE_3D", "connection_id": CONN_FAL, "model": "meshy-7.1",
                       "prompt": "A chair", "options": {"texture": True}, "variants": 1, "review": False}],
            "links": [],
        }
        cat = lambda cid, mid: {"connection": cid, "id": mid, "name": "Meshy 7.1", "mode": "fal_api",
                                "kind": "3D", "ready": True, "references_max": 4}
        states = flow_graph.evaluate(flow, flow_graph.LibraryIndex({}), catalog=cat)
        run_plan = flow_graph.plan(flow, states, price=flow_prices.price)
        self.assertEqual(run_plan["lines"][0]["mode"], "fal_api")
        self.assertEqual(run_plan["lines"][0]["price_each"], 1.20)


if __name__ == "__main__":
    unittest.main()
