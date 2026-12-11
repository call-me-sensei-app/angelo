# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scenario provider: Basic auth, credential redaction, project scoping, multi-LoRA composition,
?dryRun=true CU estimate, async job lifecycle, assetIds fallback, closing pause, and follow resume."""

import suite_isolation  # noqa: F401  First: isolated from any real provider login.

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import machine_clock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import fal_video, scenario_media, scenario_models  # noqa: E402
from angelo_agent.display_text import Text  # noqa: E402
from angelo_agent.generative import GenerationBinding  # noqa: E402
from angelo_agent.studio_generation import StopSignal  # noqa: E402
from angelo_agent.studio_http import GatewayRejection, GenerationCancelled, GenerationError  # noqa: E402
from angelo_agent.studio_state import StudioValueError  # noqa: E402
from angelo_agent.team_errors import TeamError  # noqa: E402

API_KEY = "sc_key_fixture_001"
API_SECRET = "sc_secret_fixture_99887766"
CREDENTIAL = f"{API_KEY}:{API_SECRET}"
BASIC_TOKEN = base64.b64encode(CREDENTIAL.encode("ascii")).decode("ascii")
BASIC_HEADER = "Basic " + BASIC_TOKEN
BASE = scenario_models.BASE_URL
PROJECT = "proj_StudioAlpha_01"
MODEL_ID = "flux.1-lora-hero"
JOB_ID = "job_20261210_abc123"
ASSET_ID = "asset_20261210_xyz789"
CDN_URL = "https://cdn.cloud.scenario.com/outputs/hero-1.png?sig=signed123"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+axtoAAAAASUVORK5CYII="
)
JPEG = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xd9"
WEBP = b"RIFF" + (22).to_bytes(4, "little") + b"WEBPVP8X" + (10).to_bytes(4, "little") + b"\x00" * 10


def personal_binding(credential=CREDENTIAL, model_ids=(scenario_models.DEFAULT_MODEL,), project_id=""):
    base = GenerationBinding("sc1", "scenario_api", model_ids, False, credential, BASE)
    if not project_id:
        return base
    return SimpleNamespace(
        connection_id=base.connection_id, mode=base.mode, model_ids=base.model_ids, verified=base.verified,
        _credential=credential, base_url=base.base_url, team=False, project_id=project_id,
        url=base.url, redact=base.redact,
    )


class FakeTeamTokens:
    def __init__(self, tokens=("tok-stale-0001", "tok-fresh-0002")):
        self.tokens = list(tokens)
        self.used = []

    def access_token(self, stale="", owner=""):
        if stale and self.tokens and self.tokens[0] == stale:
            self.tokens.pop(0)
        token = self.tokens[0]
        self.used.append((token, stale, owner))
        return token

    def redact(self, text):
        out = str(text)
        for token in ("tok-stale-0001", "tok-fresh-0002"):
            out = out.replace(token, "[REDACTED]")
        return out


def team_binding(tokens=None, project_id="", model_ids=(scenario_models.DEFAULT_MODEL,)):
    tok = tokens or FakeTeamTokens()
    base = GenerationBinding(
        "sc_team", "scenario_team", model_ids, True, "",
        "https://gateway.angelo.example" + scenario_models.TEAM_GATEWAY_PATH, tok, "org-1/user-1",
    )
    if not project_id:
        return base
    return SimpleNamespace(
        connection_id=base.connection_id, mode=base.mode, model_ids=base.model_ids, verified=base.verified,
        base_url=base.base_url, team=True, project_id=project_id,
        url=base.url, request_headers=base.request_headers, redact=base.redact,
    )


class FakeScenarioServer:
    """Fake Scenario v1 REST + CDN transport recording every call, verb, URL, auth header, and JSON body."""

    def __init__(self, *, base=BASE, statuses=("QUEUED", "IN_PROGRESS", "SUCCESS"), image=PNG, use_asset_ids=False,
                 models_payload=None, dry_run_payload=None, submit_error=None, job_error=None, job_id_value=JOB_ID,
                 poll_status_code=None, failing_polls=0, cdn_status_code=None, cdn_url=CDN_URL, reject_token=None,
                 transport_error=None):
        self.base = base
        self.statuses = list(statuses)
        self.image = image
        self.use_asset_ids = use_asset_ids
        self.models_payload = models_payload
        self.dry_run_payload = dry_run_payload if dry_run_payload is not None else {"credits": 1.5, "currency": "CU"}
        self.submit_error = submit_error
        self.job_error = job_error
        self.job_id_value = job_id_value
        self.poll_status_code = poll_status_code
        self.failing_polls = failing_polls
        self.cdn_status_code = cdn_status_code
        self.cdn_url = cdn_url
        self.reject_token = reject_token
        self.transport_error = transport_error
        self.calls = []
        self.bodies = []

    def __call__(self, url, body=None, headers=None, service=False, method=None, accept=(200, 201), limit=None,
                 timeout=None):
        verb = method or ("POST" if body is not None else "GET")
        hdrs = dict(headers or {})
        auth = hdrs.get("Authorization")
        self.calls.append((verb, url, auth, service))
        if self.reject_token and auth == "Bearer " + self.reject_token:
            raise GatewayRejection(TeamError("Token expired", code="UNAUTHENTICATED", status=401))
        if self.transport_error and url.startswith(self.base):
            err = GenerationError(self.transport_error)
            err.status = 401
            raise err
        parsed = urlsplit(url)
        if url.startswith(self.base + "/models") and verb == "GET":
            payload = self.models_payload if self.models_payload is not None else {"models": []}
            return json.dumps(payload).encode("utf-8")
        if url.startswith(self.base + "/generate/custom/") and verb == "POST":
            self.bodies.append(json.loads(body))
            if parse_qs(parsed.query).get("dryRun") == ["true"]:
                return json.dumps(self.dry_run_payload).encode("utf-8")
            if self.submit_error is not None:
                return json.dumps(self.submit_error).encode("utf-8")
            job = {"jobId": self.job_id_value, "status": "QUEUED"} if self.job_id_value else {}
            return json.dumps({"job": job}).encode("utf-8")
        if url == f"{self.base}/jobs/{JOB_ID}" and verb == "GET":
            if self.poll_status_code:
                err = GenerationError("Scenario rejected the request; not retried")
                err.status = self.poll_status_code
                raise err
            if self.failing_polls:
                self.failing_polls -= 1
                raise GenerationError("Scenario returned a server error (HTTP 503); not retried")
            state = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            job = {"jobId": JOB_ID, "status": state}
            if state in {"IN_PROGRESS", "RUNNING"}:
                job["progress"] = 0.6
            if state in {"SUCCESS", "SUCCEEDED"}:
                if self.use_asset_ids:
                    job["metadata"] = {"assetIds": [ASSET_ID]}
                else:
                    job["assets"] = [{"id": ASSET_ID, "url": self.cdn_url}]
            if state == "FAILED" and self.job_error is not None:
                job["error"] = self.job_error
            return json.dumps({"job": job}).encode("utf-8")
        if url == f"{self.base}/assets/{ASSET_ID}" and verb == "GET":
            return json.dumps({"asset": {"id": ASSET_ID, "url": self.cdn_url}}).encode("utf-8")
        if url == self.cdn_url and verb == "GET":
            if self.cdn_status_code:
                err = GenerationError(f"The download host rejected the request (HTTP {self.cdn_status_code})")
                err.status = self.cdn_status_code
                raise err
            return self.image
        raise AssertionError(f"Unexpected request: {verb} {url}")

    def submits(self):
        return [c for c in self.calls if c[0] == "POST" and "/generate/custom/" in c[1] and "dryRun=true" not in c[1]]


class BasicAuthAndRedactionTests(unittest.TestCase):
    def test_basic_auth_encoding_and_prefixed_input(self):
        self.assertEqual(scenario_models.basic_auth_header(CREDENTIAL), {"Authorization": BASIC_HEADER})
        self.assertEqual(scenario_models.basic_auth_header(BASIC_HEADER), {"Authorization": BASIC_HEADER})
        colon_secret = "key_1:part1:part2"
        expected = base64.b64encode(colon_secret.encode("ascii")).decode("ascii")
        self.assertEqual(scenario_models.basic_auth_header(colon_secret), {"Authorization": "Basic " + expected})

    def test_basic_auth_validation_rejects_malformed_credentials_without_leaking(self):
        bad_b64_no_colon = "Basic " + base64.b64encode(b"onlykey").decode("ascii")
        bad_b64_space = "Basic " + base64.b64encode(b"key:sec ret").decode("ascii")
        bad_b64_ctrl = "Basic " + base64.b64encode(b"key:sec\nret").decode("ascii")
        bad_b64_empty_secret = "Basic " + base64.b64encode(b"key:").decode("ascii")
        for bad in (
            None, "", 123, "missingcolon", ":onlysecret", "onlykey:", ":",
            " key:secret", "key:secret ", "api key:secret", "key:api secret",
            "key:secret\n", "key:secret\r", "key:sec\tret", "key:sec\x00ret",
            "key:sécret", "Basic ", "Basic !!!notbase64!!!", "Basic  " + BASIC_TOKEN,
            "Basic " + BASIC_TOKEN + " ", bad_b64_no_colon, bad_b64_space, bad_b64_ctrl, bad_b64_empty_secret,
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as caught:
                scenario_models.basic_auth_header(bad)
            if isinstance(bad, str) and len(bad) > 3:
                self.assertNotIn(bad, str(caught.exception))

    def test_redaction_strips_both_raw_secret_and_base64_basic_token(self):
        leaked = f"Auth failed for {CREDENTIAL} secret={API_SECRET} header={BASIC_HEADER} raw={BASIC_TOKEN}"
        clean = scenario_models.redact_text(leaked, {"Authorization": BASIC_HEADER}, CREDENTIAL)
        for forbidden in (API_SECRET, API_KEY, CREDENTIAL, BASIC_TOKEN, BASIC_HEADER):
            self.assertNotIn(forbidden, clean)
        # Even without headers, credential alone must still redact its Base64 form.
        clean_cred_only = scenario_models.redact_text(leaked, credential=CREDENTIAL)
        for forbidden in (API_SECRET, CREDENTIAL, BASIC_TOKEN):
            self.assertNotIn(forbidden, clean_cred_only)

    def test_errors_from_transport_and_json_redact_raw_secret_and_base64_token(self):
        leaked = f"Bad auth {BASIC_HEADER} token={BASIC_TOKEN} secret={API_SECRET} pair={CREDENTIAL}"
        for server in (
            FakeScenarioServer(transport_error=leaked),
            FakeScenarioServer(submit_error={"error": {"code": "UNAUTHORIZED", "message": leaked}}),
            FakeScenarioServer(statuses=("FAILED",), job_error={"code": "AUTH_ERR", "message": leaked}),
            FakeScenarioServer(statuses=("FAILED",), job_error=leaked),
        ):
            with tempfile.TemporaryDirectory() as root, self.assertRaises(GenerationError) as caught:
                scenario_media.generate(
                    personal_binding(), MODEL_ID, "Stylized knight", {}, (), Path(root),
                    lambda e: None, StopSignal(), server, poll_interval=0,
                )
            msg = str(caught.exception)
            for forbidden in (API_SECRET, API_KEY, CREDENTIAL, BASIC_TOKEN, BASIC_HEADER):
                self.assertNotIn(forbidden, msg)
        # Also verify list_models and dry_run_cost redact credentials from JSON errors.
        with self.assertRaises(GenerationError) as lm_err:
            scenario_media.list_models(
                personal_binding(),
                transport=FakeScenarioServer(models_payload={"error": {"message": leaked}}),
            )
        with self.assertRaises(GenerationError) as dr_err:
            scenario_media.dry_run_cost(
                personal_binding(), MODEL_ID, "Hero", {},
                transport=FakeScenarioServer(dry_run_payload={"error": {"message": leaked}}),
            )
        for err in (lm_err.exception, dr_err.exception):
            for forbidden in (API_SECRET, API_KEY, CREDENTIAL, BASIC_TOKEN, BASIC_HEADER):
                self.assertNotIn(forbidden, str(err))


class ProjectScopeAndModelCatalogTests(unittest.TestCase):
    def test_clean_project_id(self):
        self.assertEqual(scenario_models.clean_project_id(""), "")
        self.assertEqual(scenario_models.clean_project_id("   "), "")
        self.assertEqual(scenario_models.clean_project_id(None), "")
        self.assertEqual(scenario_models.clean_project_id(f"  {PROJECT}  "), PROJECT)
        for bad in ("proj space", "proj/sub", "proj?x=1", "proj.dot", "../etc", "proj\n1", "a" * 129, 123):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as caught:
                scenario_models.clean_project_id(bad)
            self.assertIsInstance(caught.exception.args[0], Text)
            self.assertEqual(str(caught.exception), "Enter a valid Scenario project ID")

    def test_model_catalog_dynamic_ids_and_dimensions(self):
        self.assertEqual(scenario_models.DEFAULT_MODEL, "scenario-custom")
        self.assertIn("scenario-custom", scenario_models.MODELS)
        for valid_id in ("model_abc123", "flux.1-lora-hero", "studio:char-v2.1"):
            self.assertEqual(scenario_models.clean_model_id(valid_id), valid_id)
        for bad_id in ("", ".", "..", "a/../b", "model/sub", "model id", "model\n1", "m" * 129):
            with self.subTest(bad_id=bad_id), self.assertRaises(StudioValueError):
                scenario_models.clean_model_id(bad_id)

        expected_1k = {
            "1:1": (1024, 1024), "16:9": (1344, 768), "9:16": (768, 1344),
            "4:3": (1152, 896), "3:4": (896, 1152), "21:9": (1536, 640),
        }
        for aspect, dims in expected_1k.items():
            self.assertEqual(scenario_models.dimensions(aspect, "1K"), dims)
            w2, h2 = scenario_models.dimensions(aspect, "2K")
            self.assertEqual((w2, h2), (dims[0] * 2, dims[1] * 2))
            self.assertEqual((w2 % 16, h2 % 16), (0, 0))
        with self.assertRaises(StudioValueError):
            scenario_models.dimensions("5:4", "1K")
        with self.assertRaises(StudioValueError):
            scenario_models.dimensions("1:1", "4K")

    def test_list_models_project_scoping_and_normalization(self):
        server = FakeScenarioServer(models_payload={
            "models": [
                {"id": "lora_style_1", "name": "Painterly RPG", "type": "flux-lora",
                 "projectId": PROJECT, "triggerWord": "rpgstyle"},
                {"id": "lora_char_2", "name": "Heroine", "modelType": "sdxl-lora",
                 "projectId": PROJECT, "training": {"triggerWord": "heroine_v2"}},
                {"id": "lora_other_proj", "name": "Leaked Other Project", "type": "flux-lora",
                 "projectId": "proj_Other_99"},
                {"id": "../bad_traversal", "name": "Bad"},
            ],
        })
        result = scenario_media.list_models(
            personal_binding(), project_id=PROJECT, model_type="flux-lora", limit=25, transport=server,
        )
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0], {
            "id": "lora_style_1", "name": "Painterly RPG", "type": "flux-lora",
            "project_id": PROJECT, "trigger_word": "rpgstyle", "kind": "IMAGE",
        })
        self.assertEqual(result[1]["trigger_word"], "heroine_v2")
        self.assertEqual(result[1]["kind"], "IMAGE")
        verb, url, auth, service = server.calls[0]
        self.assertEqual((verb, auth, service), ("GET", BASIC_HEADER, True))
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query, {"projectId": [PROJECT], "type": ["flux-lora"], "limit": ["25"]})

        # Binding-configured project_id scopes automatically and refuses conflicting project_id.
        scoped = personal_binding(project_id=PROJECT)
        scenario_media.list_models(scoped, transport=server)
        self.assertEqual(parse_qs(urlsplit(server.calls[-1][1]).query)["projectId"], [PROJECT])
        with self.assertRaises(GenerationError):
            scenario_media.list_models(scoped, project_id="proj_Other_99", transport=server)


class MultiLoraAndRequestTests(unittest.TestCase):
    def test_multi_lora_composition_and_parse_loras_spec(self):
        self.assertEqual(
            scenario_models.parse_loras_spec("style_lora_1:0.8, char_lora_2:0.9"),
            [{"id": "style_lora_1", "weight": 0.8}, {"id": "char_lora_2", "weight": 0.9}],
        )
        self.assertEqual(
            scenario_models.clean_loras([
                {"id": "style_lora_1", "weight": 0.8},
                ("char_lora_2", 0.9),
                "lighting_lora_3:0.5",
            ]),
            [
                {"id": "style_lora_1", "weight": 0.8},
                {"id": "char_lora_2", "weight": 0.9},
                {"id": "lighting_lora_3", "weight": 0.5},
            ],
        )
        self.assertEqual(scenario_models.clean_loras(["solo_lora"]), [{"id": "solo_lora", "weight": 1.0}])
        self.assertEqual(len(scenario_models.clean_loras([f"lora_{i}:0.5" for i in range(5)])), 5)

        # >5 LoRAs refused
        with self.assertRaises(StudioValueError):
            scenario_models.clean_loras([f"lora_{i}:0.5" for i in range(6)])
        # Duplicate LoRAs refused
        with self.assertRaises(StudioValueError):
            scenario_models.clean_loras(["style_1:0.8", {"id": "style_1", "weight": 0.5}])
        # Out-of-range / invalid weights refused
        for bad_weight in (0.04, 2.01, 0, -0.5, float("nan"), float("inf"), True, "heavy"):
            with self.subTest(bad_weight=bad_weight), self.assertRaises(StudioValueError):
                scenario_models.clean_loras([{"id": "style_1", "weight": bad_weight}])

    def test_request_body_single_lora_multi_lora_img2img_and_refusals(self):
        # Default model without scenario_model_id or loras is refused with StudioValueError.
        with self.assertRaises(StudioValueError):
            scenario_models.request(scenario_models.DEFAULT_MODEL, "A castle", {})

        # Single LoRA via scenario_model_id
        ep, body = scenario_models.request(
            scenario_models.DEFAULT_MODEL, "A castle",
            {"scenario_model_id": MODEL_ID, "aspect": "16:9", "resolution": "1K",
             "negative_prompt": "blurry", "guidance": 7.5, "steps": 30, "seed": 42},
            project_id=PROJECT,
        )
        self.assertEqual(ep, f"/generate/custom/{MODEL_ID}")
        self.assertEqual(body, {
            "prompt": "A castle", "width": 1344, "height": 768, "numOutputs": 1,
            "negativePrompt": "blurry", "guidance": 7.5, "numInferenceSteps": 30,
            "seed": 42, "projectId": PROJECT,
        })

        # 3 combined LoRAs via parse_loras_spec string shorthand (falls back to first LoRA ID)
        ep3, body3 = scenario_models.request(
            scenario_models.DEFAULT_MODEL, "Hero portrait",
            {"loras": "style_1:0.8, char_2:0.9, mood_3:0.4", "resolution": "2K", "aspect": "3:4"},
        )
        self.assertEqual(ep3, "/generate/custom/style_1")
        self.assertEqual((body3["width"], body3["height"]), (1792, 2304))
        self.assertEqual(body3["loras"], [
            {"modelId": "style_1", "weight": 0.8},
            {"modelId": "char_2", "weight": 0.9},
            {"modelId": "mood_3", "weight": 0.4},
        ])

        # img2img reference + default & custom strength
        ep_img, body_img = scenario_models.request(MODEL_ID, "Paint over", {}, references=["data:image/png;base64,AA=="])
        self.assertEqual(ep_img, f"/generate/custom/{MODEL_ID}")
        self.assertEqual((body_img["image"], body_img["strength"]), ("data:image/png;base64,AA==", 0.75))
        _, body_custom = scenario_models.request(
            MODEL_ID, "Paint over", {"strength": 0.35}, references=["https://example.com/ref.png"],
        )
        self.assertEqual(body_custom["strength"], 0.35)

        # Validation refusals
        for prompt, opts, refs in (
            ("", {"scenario_model_id": MODEL_ID}, ()),
            ("ok", {"scenario_model_id": MODEL_ID, "guidance": 0.5}, ()),
            ("ok", {"scenario_model_id": MODEL_ID, "guidance": 25.0}, ()),
            ("ok", {"scenario_model_id": MODEL_ID, "steps": 0}, ()),
            ("ok", {"scenario_model_id": MODEL_ID, "steps": 61}, ()),
            ("ok", {"scenario_model_id": MODEL_ID, "steps": 10.5}, ()),
            ("ok", {"scenario_model_id": MODEL_ID, "seed": -1}, ()),
            ("ok", {"scenario_model_id": MODEL_ID, "strength": 0.01}, ("data:image/png;base64,AA==",)),
            ("ok", {"scenario_model_id": MODEL_ID, "strength": 1.1}, ("data:image/png;base64,AA==",)),
            ("ok", {"scenario_model_id": MODEL_ID}, ("data:image/png;base64,A=", "data:image/png;base64,B=")),
        ):
            with self.subTest(prompt=prompt, opts=opts), self.assertRaises(StudioValueError):
                scenario_models.request(scenario_models.DEFAULT_MODEL, prompt, opts, refs)
        with self.assertRaises(StudioValueError):
            scenario_models.request(MODEL_ID, "ok", {"project_id": "proj_B"}, project_id="proj_A")


class DryRunAndTeamAuthTests(unittest.TestCase):
    def test_dry_run_cost_estimate_with_loras_project_and_reference(self):
        with tempfile.TemporaryDirectory() as root:
            ref = Path(root) / "ref.png"
            ref.write_bytes(PNG)
            server = FakeScenarioServer(dry_run_payload={"cost": {"creativeUnits": 3.25}})
            estimate = scenario_media.dry_run_cost(
                personal_binding(), scenario_models.DEFAULT_MODEL, "Isometric tavern",
                {"loras": "style_1:0.8, prop_2:0.6", "strength": 0.5},
                [{"path": str(ref)}], project_id=PROJECT, transport=server,
            )
        self.assertEqual(estimate["credits"], 3.25)
        self.assertEqual(estimate["raw"], {"cost": {"creativeUnits": 3.25}})
        self.assertEqual(len(server.calls), 1)
        verb, url, auth, service = server.calls[0]
        self.assertEqual((verb, auth, service), ("POST", BASIC_HEADER, True))
        self.assertEqual(url, f"{BASE}/generate/custom/style_1?dryRun=true")
        self.assertEqual(server.bodies[0]["projectId"], PROJECT)
        self.assertEqual(server.bodies[0]["strength"], 0.5)
        self.assertTrue(server.bodies[0]["image"].startswith("data:image/png;base64,"))
        self.assertEqual(server.submits(), [])

    def test_team_binding_uses_bearer_gateway_and_renews_once_on_unauthenticated(self):
        tokens = FakeTeamTokens(["tok-stale-0001", "tok-fresh-0002"])
        gw_base = "https://gateway.angelo.example" + scenario_models.TEAM_GATEWAY_PATH
        server = FakeScenarioServer(base=gw_base, reject_token="tok-stale-0001",
                                    models_payload={"models": [{"id": MODEL_ID, "name": "Hero", "projectId": PROJECT}]})
        models = scenario_media.list_models(team_binding(tokens, project_id=PROJECT), transport=server)
        self.assertEqual([m["id"] for m in models], [MODEL_ID])
        self.assertEqual([c[2] for c in server.calls], ["Bearer tok-stale-0001", "Bearer tok-fresh-0002"])
        self.assertTrue(all(c[1].startswith(gw_base + "/models?") for c in server.calls))
        # Ensure team errors redact the team token, and team generate routes through gateway with Bearer auth.
        err_server = FakeScenarioServer(base=gw_base, transport_error="Gateway saw Bearer tok-fresh-0002")
        with self.assertRaises(GenerationError) as caught:
            scenario_media.dry_run_cost(team_binding(FakeTeamTokens(["tok-fresh-0002"])), MODEL_ID, "ok", {},
                                        transport=err_server)
        self.assertNotIn("tok-fresh-0002", str(caught.exception))

        gen_server = FakeScenarioServer(base=gw_base, statuses=("QUEUED", "SUCCESS"))
        with tempfile.TemporaryDirectory() as root:
            res = scenario_media.generate(
                team_binding(FakeTeamTokens(["tok-fresh-0002"]), project_id=PROJECT), MODEL_ID, "Team knight",
                {}, (), Path(root), lambda e: None, StopSignal(), gen_server, poll_interval=0,
            )
            self.assertEqual((Path(root) / res["files"][0]).read_bytes(), PNG)
        self.assertEqual(gen_server.bodies[0]["projectId"], PROJECT)
        for _verb, url, auth, _service in gen_server.calls:
            self.assertEqual(auth, "Bearer tok-fresh-0002" if url.startswith(gw_base) else None)
            self.assertFalse((auth or "").startswith("Basic "))


class LifecycleAndResumeTests(unittest.TestCase):
    def run_one(self, server, *, model=MODEL_ID, options=None, references=(), project_id="", cancel=None):
        with tempfile.TemporaryDirectory() as root:
            events, signal = [], cancel or StopSignal()

            def emit(event):
                events.append(event)
                if cancel is not None and "scenario_job" in event:
                    signal.set()

            result = scenario_media.generate(
                personal_binding(), model, "Stylized knight", options or {}, references, Path(root),
                emit, signal, server, project_id=project_id, poll_interval=0,
            )
            saved = (Path(root) / result["files"][0]).read_bytes()
            return result, events, saved

    def test_full_lifecycle_single_submit_saved_before_poll_and_no_cdn_auth(self):
        with tempfile.TemporaryDirectory() as root:
            ref = Path(root) / "sketch.png"
            ref.write_bytes(PNG)
            server = FakeScenarioServer(statuses=("QUEUED", "IN_PROGRESS", "SUCCESS"), image=PNG)
            result, events, data = self.run_one(
                server, model=scenario_models.DEFAULT_MODEL,
                options={"loras": "style_1:0.8, char_2:0.9", "strength": 0.6},
                references=[{"path": str(ref)}], project_id=PROJECT,
            )
        self.assertEqual(result, {"status": "ready", "progress": 100, "files": ["image-1.png"], "thumbnail": "image-1.png"})
        self.assertEqual(data, PNG)
        self.assertEqual(len(server.submits()), 1)
        self.assertEqual(server.bodies[0]["projectId"], PROJECT)
        self.assertEqual(server.bodies[0]["strength"], 0.6)
        self.assertTrue(server.bodies[0]["image"].startswith("data:image/png;base64,"))
        saved_event = next(e for e in events if "scenario_job" in e)
        self.assertEqual((saved_event["scenario_job"], saved_event["task_id"], saved_event["status"]),
                         (JOB_ID, JOB_ID, "queued"))
        self.assertLess(events.index(saved_event), [e.get("status") for e in events].index("downloading"))
        for _verb, url, auth, _service in server.calls:
            with self.subTest(url=url):
                self.assertEqual(auth, BASIC_HEADER if url.startswith(BASE) else None)

    def test_asset_ids_fallback_and_magic_bytes_for_jpeg_webp_and_invalid(self):
        for payload, expected_file in ((JPEG, "image-1.jpg"), (WEBP, "image-1.webp")):
            with self.subTest(expected_file=expected_file):
                server = FakeScenarioServer(statuses=("PENDING", "RUNNING", "SUCCEEDED"),
                                            image=payload, use_asset_ids=True)
                result, _events, saved = self.run_one(server)
                self.assertEqual(result["files"], [expected_file])
                self.assertEqual(result["thumbnail"], expected_file)
                self.assertEqual(saved, payload)
                self.assertTrue(any(c[1] == f"{BASE}/assets/{ASSET_ID}" and c[2] == BASIC_HEADER for c in server.calls))
                self.assertTrue(any(c[1] == CDN_URL and c[2] is None for c in server.calls))

        with self.assertRaises(GenerationError):
            self.run_one(FakeScenarioServer(image=b"<html>not an image</html>"))
        bad_png = PNG[:16] + (99999).to_bytes(4, "big") + (99999).to_bytes(4, "big") + PNG[24:]
        with self.assertRaises(GenerationError):
            self.run_one(FakeScenarioServer(image=bad_png))

    def test_closing_pause_and_follow_resume_without_resubmit(self):
        cancel = StopSignal()
        cancel.closing = True
        server = FakeScenarioServer(statuses=("QUEUED",))
        with self.assertRaises(fal_video.MonitoringPaused):
            self.run_one(server, cancel=cancel)
        self.assertEqual(len(server.submits()), 1)

        resume_server = FakeScenarioServer(statuses=("SUCCESS",), use_asset_ids=True)
        started = machine_clock.start(self)
        with tempfile.TemporaryDirectory() as root:
            result = scenario_media.follow(
                personal_binding(), JOB_ID, Path(root), lambda e: None, StopSignal(),
                resume_server, poll_interval=30,
            )
            self.assertEqual((Path(root) / "image-1.png").read_bytes(), PNG)
        started.assert_within(5)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(resume_server.submits(), [])

    def test_stop_before_and_after_submit_transient_errors_and_body_cap(self):
        # Stop before submit sends nothing.
        pre_cancel = StopSignal()
        pre_cancel.set()
        idle = FakeScenarioServer()
        with tempfile.TemporaryDirectory() as root, self.assertRaises(GenerationCancelled):
            scenario_media.generate(personal_binding(), MODEL_ID, "Hero", {}, (), Path(root),
                                    lambda e: None, pre_cancel, idle)
        self.assertEqual(idle.calls, [])

        # Remote Stop after submit finishes the already-billed job without re-submitting.
        post_cancel = StopSignal()
        post_cancel.remote = True
        finishing_server = FakeScenarioServer(statuses=("IN_PROGRESS", "SUCCESS"))
        result, events, saved = self.run_one(finishing_server, cancel=post_cancel)
        self.assertEqual((result["status"], saved, len(finishing_server.submits())), ("ready", PNG, 1))
        self.assertIn("finishing", [e.get("status") for e in events])

        # CANCELED status, missing job ID, terminal 404 read, transient poll failures, expired CDN link.
        with self.assertRaises(GenerationCancelled):
            self.run_one(FakeScenarioServer(statuses=("CANCELED",)))
        with self.assertRaises(GenerationError) as no_id:
            self.run_one(FakeScenarioServer(job_id_value=""))
        self.assertIn("dashboard", str(no_id.exception))
        with self.assertRaises(GenerationError) as gone:
            self.run_one(FakeScenarioServer(poll_status_code=404))
        self.assertNotIsInstance(gone.exception, fal_video.MonitoringPaused)
        with self.assertRaises(fal_video.MonitoringPaused):
            self.run_one(FakeScenarioServer(failing_polls=fal_video.STATUS_FAILURES))
        res_retry, _ev, _bytes = self.run_one(FakeScenarioServer(failing_polls=2))
        self.assertEqual(res_retry["status"], "ready")
        with self.assertRaises(GenerationError) as expired:
            self.run_one(FakeScenarioServer(cdn_status_code=403))
        self.assertNotIsInstance(expired.exception, fal_video.MonitoringPaused)
        self.assertIn(JOB_ID, str(expired.exception))
        with self.assertRaises(fal_video.MonitoringPaused):
            self.run_one(FakeScenarioServer(cdn_status_code=503))
        for bad_cdn in ("http://cdn.cloud.scenario.com/out.png", "https://user:pass@cdn.cloud.scenario.com/out.png"):
            with self.subTest(bad_cdn=bad_cdn), self.assertRaises(GenerationError) as bad_url:
                self.run_one(FakeScenarioServer(cdn_url=bad_cdn))
            self.assertNotIsInstance(bad_url.exception, fal_video.MonitoringPaused)
            self.assertIn(JOB_ID, str(bad_url.exception))

        # Binding-configured project_id is strictly enforced on generate.
        scoped_server = FakeScenarioServer(statuses=("SUCCESS",))
        with tempfile.TemporaryDirectory() as root:
            scenario_media.generate(personal_binding(project_id=PROJECT), MODEL_ID, "Hero", {}, (), Path(root),
                                    lambda e: None, StopSignal(), scoped_server, poll_interval=0)
            self.assertEqual(scoped_server.bodies[0]["projectId"], PROJECT)
            with self.assertRaises((GenerationError, StudioValueError)):
                scenario_media.generate(personal_binding(project_id=PROJECT), MODEL_ID, "Hero",
                                        {"project_id": "proj_Other"}, (), Path(root),
                                        lambda e: None, StopSignal(), FakeScenarioServer(), poll_interval=0)

        # Body size cap refuses before any request (both personal MAX_BODY and team MAX_TEAM_BODY).
        with tempfile.TemporaryDirectory() as root:
            ref = Path(root) / "big.png"
            ref.write_bytes(PNG)
            capped = FakeScenarioServer()
            with patch.object(scenario_media, "MAX_BODY", 100), self.assertRaises(GenerationError) as big:
                scenario_media.generate(personal_binding(), MODEL_ID, "Hero", {}, [{"path": str(ref)}], Path(root),
                                        lambda e: None, StopSignal(), capped, poll_interval=0)
            with patch.object(scenario_media, "MAX_TEAM_BODY", 100), self.assertRaises(GenerationError):
                scenario_media.generate(team_binding(), MODEL_ID, "Hero", {}, [{"path": str(ref)}], Path(root),
                                        lambda e: None, StopSignal(), capped, poll_interval=0)
        self.assertIn("too large", str(big.exception))
        self.assertEqual(capped.calls, [])
        self.assertLess(scenario_media.MAX_TEAM_BODY, 32 * 2 ** 20)


if __name__ == "__main__":
    unittest.main()
