# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""HappyWan on an Alibaba Cloud Model Studio key: workspace-host validation, task body, one billable submit,
safe cancel vs closing, resume, credential destination binding, route portability, prices, and pickers."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.

import base64
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import machine_clock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import (  # noqa: E402
    alibaba_models,
    alibaba_video,
    connections,
    credential_binding,
    fal_models,
    fal_video,
    flow_prices,
    generative,
    media_disclosure,
    model_routes,
    studio_http,
    video_resume,
)
from angelo_agent.api_connections import CheckResult  # noqa: E402
from angelo_agent.generative import GenerationBinding  # noqa: E402
from angelo_agent.provider_registry import GENAI, SPECS, model_kind  # noqa: E402
from angelo_agent.studio_generation import StopSignal, StudioJobs  # noqa: E402
from angelo_agent.studio_http import GenerationCancelled, GenerationError  # noqa: E402
from angelo_agent.studio_state import StudioLibrary, StudioValueError, card_status, job_provider, model_options  # noqa: E402
from angelo_agent.studio_video_ui import picker_note, rate_note  # noqa: E402

KEY = "sk-alibaba-fixture-key-0123456789abcdef"
WORKSPACE = "llm-testworkspace01"
REGION = "ap-southeast-1"
BASE = f"https://{WORKSPACE}.{REGION}.maas.aliyuncs.com/api/v1"
CREATE_URL = BASE + alibaba_video.CREATE_ROUTE
TASK = "task-20261210-abc123"
TASK_URL = BASE + alibaba_video.TASK_ROUTE + "/" + TASK
CANCEL_URL = TASK_URL + "/cancel"
VIDEO_URL = "https://dashscope-result-sgp.oss-ap-southeast-1.aliyuncs.com/out.mp4?Expires=999"
MP4 = b"\0\0\0\x20ftypisom" + b"\0" * 64
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+axtoAAAAASUVORK5CYII=")
MODEL = alibaba_models.DEFAULT_MODEL
OPTIONS = {"duration": 5, "resolution": "720p", "aspect": "16:9", "audio": False}


def binding(workspace=WORKSPACE, region=REGION):
    return GenerationBinding(
        "ms1", "model_studio_api",
        tuple(m["id"] for m in SPECS["model_studio_api"]["models"]),
        False, KEY, alibaba_models.workspace_base_url(workspace, region),
    )


class ModelStudio:
    """A fake Alibaba Cloud Model Studio server: records every call; ``statuses`` answer in order."""

    def __init__(self, statuses=("PENDING", "RUNNING", "SUCCEEDED"), error=None, create_error=None,
                 failing_reads=0, video=MP4, read_status=None, video_status=None, task=TASK):
        self.calls, self.statuses, self.error, self.create_error = [], list(statuses), error, create_error
        self.failing_reads, self.video, self.read_status, self.video_status = failing_reads, video, read_status, video_status
        self.bodies, self.task = [], task

    def __call__(self, url, body=None, headers=None, service=False, method=None, accept=(200, 201), limit=None,
                 timeout=None):
        verb = method or ("POST" if body is not None else "GET")
        hdrs = dict(headers or {})
        self.calls.append((verb, url, hdrs.get("Authorization"), hdrs.get("X-DashScope-Async")))
        if url == CREATE_URL and verb == "POST":
            self.bodies.append(json.loads(body))
            if self.create_error:
                return json.dumps(self.create_error).encode()
            return json.dumps({"output": {"task_id": self.task, "task_status": "PENDING"} if self.task else {},
                               "request_id": "req-1"}).encode()
        if url == CANCEL_URL and verb == "POST":
            if self.statuses[0] == "PENDING":
                self.statuses = ["CANCELED"]
                return json.dumps({"output": {}, "request_id": "req-cancel"}).encode()
            raise GenerationError("Alibaba Model Studio rejected the request (HTTP 400); not retried")
        if url == TASK_URL and verb == "GET":
            if self.read_status:
                error = GenerationError("Alibaba Model Studio rejected the request; not retried")
                error.status = self.read_status
                raise error
            if self.failing_reads:
                self.failing_reads -= 1
                raise GenerationError("Alibaba Model Studio returned a server error (HTTP 503); not retried")
            state = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            output = {"task_id": TASK, "task_status": state}
            if state == "SUCCEEDED":
                output["video_url"] = VIDEO_URL
            if state == "FAILED" and self.error:
                output.update(self.error)
            return json.dumps({"output": output, "request_id": "req-poll"}).encode()
        if url == VIDEO_URL:
            if self.video_status:
                error = GenerationError("The download host rejected the request (HTTP 403)")
                error.status = self.video_status
                raise error
            return self.video
        raise AssertionError("unexpected request " + verb + " " + url)

    def creates(self):
        return [c for c in self.calls if c[1] == CREATE_URL]

    def cancels(self):
        return [c for c in self.calls if c[1] == CANCEL_URL]


class WorkspaceAndRequestTests(unittest.TestCase):
    def test_workspace_id_region_and_ssrf_host_guards(self):
        self.assertEqual(alibaba_models.clean_workspace_id("  LLM-Abc123  "), "llm-abc123")
        self.assertEqual(alibaba_models.valid_region(""), "ap-southeast-1")
        for region_id, _label in alibaba_models.REGIONS:
            host = alibaba_models.workspace_host("llm-abc123", region_id)
            self.assertEqual(host, f"llm-abc123.{region_id}.maas.aliyuncs.com")
            self.assertTrue(alibaba_models.is_workspace_host(host))
            self.assertTrue(studio_http.admitted_service_host(host))
            self.assertEqual(studio_http.service_name(f"https://{host}/api/v1/tasks/1"), "Alibaba Model Studio")
        for bad_ws in ("", "a", "-abc", "llm.abc", "llm/abc", "llm_abc", "llm abc", "llm@evil", "a" * 64):
            with self.subTest(bad_ws=bad_ws), self.assertRaises(ValueError):
                alibaba_models.clean_workspace_id(bad_ws)
        for bad_region in ("ap-south-1", "us-west-2", "ap-southeast-1.evil"):
            with self.subTest(bad_region=bad_region), self.assertRaises(ValueError):
                alibaba_models.valid_region(bad_region)
        # Qwen API (coding BYOK) uses dashscope-intl.aliyuncs.com, so it is an admitted provider host
        # in studio_http, while remaining strictly rejected as an Alibaba Model Studio video workspace host.
        self.assertFalse(alibaba_models.is_workspace_host("dashscope-intl.aliyuncs.com"))
        self.assertTrue(studio_http.admitted_service_host("dashscope-intl.aliyuncs.com"))
        for bad_host in (
            "dashscope.aliyuncs.com",
            "maas.aliyuncs.com",
            "evil.maas.aliyuncs.com",
            "a.b.ap-southeast-1.maas.aliyuncs.com",
            "llm-abc.ap-southeast-1.maas.aliyuncs.com.evil.com",
            "llm-abc.ap-south-1.maas.aliyuncs.com",
            "127.0.0.1",
            "localhost",
        ):
            with self.subTest(bad_host=bad_host):
                self.assertFalse(alibaba_models.is_workspace_host(bad_host))
                self.assertFalse(studio_http.admitted_service_host(bad_host))

    def test_text_frames_and_references_build_official_body_shape(self):
        _route, text = alibaba_models.request(MODEL, "A fox", OPTIONS)
        self.assertEqual(text["model"], "happywan")
        self.assertEqual(text["input"], {"prompt": "A fox"})
        self.assertNotIn("media", text["input"])
        self.assertEqual(text["parameters"], {
            "reference_task_type": "auto", "resolution": "720P", "ratio": "16:9",
            "duration": 5, "audio": False, "output_format": "mp4", "watermark": False,
        })
        _route, frames = alibaba_models.request("happywan-prime", "", {"duration": 2, "resolution": "480p", "audio": True},
                                                first="data:a", last="data:b")
        self.assertEqual(frames["input"], {"media": [
            {"type": "first_frame", "url": "data:a"}, {"type": "last_frame", "url": "data:b"},
        ]})
        self.assertEqual((frames["parameters"]["ratio"], frames["parameters"]["resolution"],
                          frames["parameters"]["duration"], frames["parameters"]["audio"],
                          frames["parameters"]["reference_task_type"]),
                         ("adaptive", "480P", 2, True, "auto"))
        _route, refs = alibaba_models.request(MODEL, "A fox", {"duration": 45, "resolution": "1080p", "aspect": "9:16"},
                                              references=["data:a", "data:b"])
        self.assertEqual(refs["input"]["media"], [
            {"type": "reference_image", "url": "data:a"}, {"type": "reference_image", "url": "data:b"},
        ])
        self.assertEqual((refs["parameters"]["reference_task_type"], refs["parameters"]["resolution"],
                          refs["parameters"]["ratio"], refs["parameters"]["duration"]),
                         ("reference", "1080P", "9:16", 45))

    def test_every_model_is_a_video_model_with_dated_prices_and_route_validation(self):
        for model, expected_rates in (
            ("happywan", {"480p": 0.05, "720p": 0.10, "1080p": 0.20}),
            ("happywan-prime", {"480p": 0.068, "720p": 0.14, "1080p": 0.28}),
        ):
            with self.subTest(model=model):
                self.assertTrue(fal_models.is_video_model(model))
                self.assertEqual(model_kind("model_studio_api", model), "VIDEO")
                self.assertEqual(model_kind("model_studio_team", model), "VIDEO")
                for res, expected in expected_rates.items():
                    self.assertAlmostEqual(flow_prices.rate("model_studio_api", model, res), expected, 4)
                    self.assertAlmostEqual(flow_prices.rate("model_studio_team", model, res), expected, 4)
        with self.assertRaises(StudioValueError):
            fal_video.validate_any("happywan", "A fox", OPTIONS, {"videos": [{"path": "x.mp4"}]})
        fal_video.validate_any("happy-wan", "A fox", OPTIONS, {"videos": [{"path": "x.mp4"}]})

    def test_refusals_and_pre_submit_stop_send_nothing(self):
        ms = ModelStudio()
        cancel = StopSignal()
        cancel.set()
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(GenerationCancelled):
                alibaba_video.generate(binding(), MODEL, "A fox", OPTIONS, {}, Path(root), lambda e: None, cancel, ms)
            for prompt, options, inputs in (
                ("", OPTIONS, {}),
                ("A fox", {"duration": 1}, {}),
                ("A fox", {"duration": 46}, {}),
                ("A fox", dict(OPTIONS, resolution="4k"), {}),
                ("A fox", OPTIONS, {"videos": [{"path": "x.mp4"}]}),
                ("A fox", OPTIONS, {"references": [{"path": f"r{i}.png"} for i in range(51)]}),
            ):
                with self.subTest(prompt=prompt, options=options), self.assertRaises((StudioValueError, ValueError)):
                    alibaba_video.generate(binding(), MODEL, prompt, options, inputs, Path(root), lambda e: None,
                                           StopSignal(), ms, poll_interval=0)
        self.assertEqual(ms.calls, [])


class GenerateTests(unittest.TestCase):
    def run_one(self, ms, inputs=None, cancel=None):
        with tempfile.TemporaryDirectory() as root:
            events, signal = [], cancel or StopSignal()

            def emit(event):
                events.append(event)
                if cancel is not None and "alibaba_task" in event:
                    signal.set()
            result = alibaba_video.generate(binding(), MODEL, "A fox", OPTIONS, inputs or {}, Path(root),
                                            emit, signal, ms, poll_interval=0)
            return result, events, (Path(root) / "video.mp4").read_bytes()

    def test_one_async_submit_saved_before_polling_and_key_only_on_workspace_host(self):
        with tempfile.TemporaryDirectory() as root:
            frame = Path(root) / "frame.png"
            frame.write_bytes(PNG)
            ms = ModelStudio()
            result, events, video = self.run_one(ms, {"first": {"path": str(frame), "name": "frame"}})
        self.assertEqual((result["status"], result["files"], video), ("ready", ["video.mp4"], MP4))
        self.assertEqual(len(ms.creates()), 1)
        self.assertEqual(ms.creates()[0][3], "enable")
        self.assertTrue(ms.bodies[0]["input"]["media"][0]["url"].startswith("data:image/png;base64,"))
        saved = next(e for e in events if "alibaba_task" in e)
        self.assertLess(events.index(saved), [e.get("status") for e in events].index("downloading"))
        for _verb, url, authorization, async_header in ms.calls:
            with self.subTest(url=url):
                self.assertEqual(authorization, "Bearer " + KEY if url.startswith(BASE) else None)
                self.assertEqual(async_header, "enable" if url == CREATE_URL else None)

    def test_failed_and_unknown_tasks_report_sanitized_errors(self):
        with self.assertRaises(GenerationError) as caught:
            self.run_one(ModelStudio(statuses=("FAILED",),
                                     error={"code": "DataInspectionFailed", "message": "blocked " + KEY}))
        self.assertNotIn(KEY, str(caught.exception))
        with self.assertRaises(GenerationError) as create_err:
            self.run_one(ModelStudio(create_error={"code": "InvalidApiKey", "message": "bad " + KEY}))
        self.assertNotIn(KEY, str(create_err.exception))
        with self.assertRaises(GenerationError) as unknown_err:
            self.run_one(ModelStudio(statuses=("UNKNOWN",)))
        self.assertIn(TASK, str(unknown_err.exception))

    def test_not_an_mp4_expired_link_missing_task_id_and_body_cap(self):
        with self.assertRaises(GenerationError):
            self.run_one(ModelStudio(video=b"<html>nope</html>"))
        with self.assertRaises(GenerationError) as expired:
            self.run_one(ModelStudio(video_status=403))
        self.assertNotIsInstance(expired.exception, fal_video.MonitoringPaused)
        self.assertIn(TASK, str(expired.exception))
        with self.assertRaises(GenerationError) as no_id:
            self.run_one(ModelStudio(task=""))
        self.assertIn("console", str(no_id.exception))
        with tempfile.TemporaryDirectory() as root:
            frame = Path(root) / "frame.png"
            frame.write_bytes(PNG)
            ms = ModelStudio()
            with patch.object(alibaba_video, "MAX_BODY", 100), self.assertRaises(GenerationError) as big:
                self.run_one(ms, {"first": {"path": str(frame), "name": "frame"}})
        self.assertIn("too large", str(big.exception))
        self.assertEqual(ms.calls, [])
        self.assertLess(alibaba_video.MAX_TEAM_BODY, 32 * 2 ** 20)

    def test_stop_cancels_pending_but_never_discards_running_or_finished_video(self):
        cancel_pending = StopSignal()
        cancel_pending.remote = True
        ms_pending = ModelStudio(statuses=("PENDING",))
        with self.assertRaises(GenerationCancelled):
            self.run_one(ms_pending, cancel=cancel_pending)
        self.assertEqual(len(ms_pending.cancels()), 1)

        for statuses in (("RUNNING", "SUCCEEDED"), ("SUCCEEDED",)):
            cancel_running = StopSignal()
            cancel_running.remote = True
            ms_running = ModelStudio(statuses=statuses)
            result, _events, video = self.run_one(ms_running, cancel=cancel_running)
            self.assertEqual((result["status"], video), ("ready", MP4), statuses)
            self.assertEqual(len(ms_running.cancels()), 1, statuses)

    def test_closing_pauses_without_cancel_and_transient_vs_terminal_reads(self):
        cancel = StopSignal()
        cancel.closing = True
        ms = ModelStudio(statuses=("PENDING",))
        with self.assertRaises(fal_video.MonitoringPaused):
            self.run_one(ms, cancel=cancel)
        self.assertEqual(ms.cancels(), [])

        with self.assertRaises(GenerationError) as gone:
            self.run_one(ModelStudio(read_status=404))
        self.assertNotIsInstance(gone.exception, fal_video.MonitoringPaused)
        with self.assertRaises(fal_video.MonitoringPaused):
            self.run_one(ModelStudio(failing_reads=fal_video.STATUS_FAILURES))
        result, _events, _video = self.run_one(ModelStudio(failing_reads=2))
        self.assertEqual(result["status"], "ready")

    def test_resumed_task_is_read_immediately(self):
        ms = ModelStudio(statuses=("SUCCEEDED",))
        started = machine_clock.start(self)
        with tempfile.TemporaryDirectory() as root:
            alibaba_video.follow(binding(), TASK, Path(root), lambda e: None, StopSignal(), ms, poll_interval=30)
        started.assert_within(5)


class JobAndResumeTests(unittest.TestCase):
    def wait(self, jobs, identity):
        deadline = time.monotonic() + CAP_S
        while identity in jobs.active and time.monotonic() < deadline:
            jobs.pump()
            time.sleep(0.01)
        jobs.pump()

    def test_closing_keeps_task_and_next_session_resumes_without_resubmit(self):
        with tempfile.TemporaryDirectory() as root:
            library = StudioLibrary(root)
            asset = library.add("VIDEO", "A fox", "HappyWan", "ms1", mode="model_studio_api", model_id=MODEL,
                                options=OPTIONS)
            ms = ModelStudio(statuses=("PENDING",))
            jobs = StudioJobs(library, ms)
            jobs.start(asset, binding(), OPTIONS, {"first": None, "last": None, "references": []})
            deadline = time.monotonic() + CAP_S
            while not ms.creates() and time.monotonic() < deadline:
                time.sleep(0.01)
            jobs.close()
            self.wait(jobs, asset["id"])
            self.assertEqual(ms.cancels(), [])
            later = StudioLibrary(root)
            saved = later.assets[asset["id"]]
            self.assertIn(saved["status"], fal_video.RESUMABLE)
            self.assertEqual(saved["alibaba_task"], TASK)
            video_resume._next_resume.clear()
            ms_after = ModelStudio()
            jobs = StudioJobs(later, ms_after)
            with patch.object(fal_video, "POLL_SECONDS", 0):
                video_resume.tick(later, jobs, lambda _i: binding(), lambda *a: False)
                self.wait(jobs, asset["id"])
            self.assertEqual(later.assets[asset["id"]]["status"], "ready")
            self.assertEqual(ms_after.creates(), [])

    def test_saved_task_never_resumes_on_another_provider_and_cards_name_provider(self):
        with tempfile.TemporaryDirectory() as root:
            library = StudioLibrary(root)
            asset = library.add("VIDEO", "A fox", "HappyWan", "ms1", mode="model_studio_api", model_id=MODEL)
            library.update(dict(asset, status="queued", alibaba_task=TASK))
            video_resume._next_resume.clear()
            fal = GenerationBinding("ms1", "fal_api", ("happy-wan",), True, "fal-key")
            ms = ModelStudio()
            video_resume.tick(library, StudioJobs(library, ms), lambda _i: fal, lambda *a: False)
            self.assertEqual(ms.calls, [])
            self.assertEqual(library.assets[asset["id"]]["error"], video_resume.ALIBABA[video_resume.RECONNECT])
        direct = {"kind": "VIDEO", "mode": "model_studio_api", "status": "queued"}
        team = {"kind": "VIDEO", "mode": "model_studio_team", "status": "submitting"}
        self.assertEqual([job_provider(a) for a in (direct, team, {"alibaba_task": TASK})],
                         ["Alibaba Model Studio", "Alibaba Model Studio", "Alibaba Model Studio"])
        self.assertEqual(card_status(direct), "Queued at Alibaba Model Studio…")
        self.assertEqual(card_status(team), "Sending to Alibaba Model Studio…")


class ConnectionBindingPortabilityAndPickerTests(unittest.TestCase):
    def test_store_binding_and_cross_workspace_key_isolation(self):
        with tempfile.TemporaryDirectory() as root:
            store = connections.ConnectionStore(root)
            with self.assertRaises(ValueError):
                store.add("ALIBABA", "API_KEY", "Bad", group=GENAI, workspace_id="", region=REGION)
            rec = store.add("ALIBABA", "API_KEY", "Studio SG", group=GENAI, workspace_id="LLM-MySpace01", region="us-east-1")
            self.assertEqual((rec["workspace_id"], rec["region"]), ("llm-myspace01", "us-east-1"))
            reloaded = connections.ConnectionStore(root).records[rec["id"]]
            self.assertEqual((reloaded["workspace_id"], reloaded["region"]), ("llm-myspace01", "us-east-1"))

            bound = generative.bind_generation(
                reloaded, KEY, CheckResult("verified", "ok", True, list(SPECS["model_studio_api"]["models"])))
            self.assertEqual(bound.base_url, "https://llm-myspace01.us-east-1.maas.aliyuncs.com/api/v1")

            self.assertIsNone(credential_binding.provider_route("model_studio_api", workspace_id="", region=REGION))
            self.assertIsNone(credential_binding.record_route(dict(reloaded, workspace_id=None)))
            route = credential_binding.record_route(reloaded)
            self.assertEqual(route["destination"], "https://llm-myspace01.us-east-1.maas.aliyuncs.com/api/v1")
            self.assertIsNone(credential_binding.legacy_route(reloaded))

            # Saved key bound to workspace A restores on workspace A, never on workspace B or another region,
            # and bare pre-binding keys are always refused.
            packed = credential_binding.pack_stored(route, KEY)
            self.assertEqual(credential_binding.restore_saved(packed, reloaded), (KEY, False))
            with self.assertRaises(ValueError):
                credential_binding.restore_saved(KEY, reloaded)
            other_ws = dict(reloaded, workspace_id="llm-other999")
            with self.assertRaises(ValueError):
                credential_binding.restore_saved(packed, other_ws)
            other_region = dict(reloaded, region="ap-southeast-1")
            with self.assertRaises(ValueError):
                credential_binding.restore_saved(packed, other_region)

    def test_model_routes_disclosure_and_side_by_side_pickers(self):
        for canonical, ms_id, fal_id in (
            ("alibaba/happy-wan", "happywan", "happy-wan"),
            ("alibaba/happy-wan-prime", "happywan-prime", "happy-wan-prime"),
        ):
            self.assertEqual(model_routes.canonical_id("model_studio_api", ms_id), canonical)
            self.assertEqual(model_routes.canonical_id("fal_api", fal_id), canonical)
            self.assertEqual(model_routes.resolve_portable_model("model_studio_api", canonical), ms_id)
            self.assertEqual(model_routes.resolve_portable_model("fal_team", canonical), fal_id)
            self.assertEqual(
                model_routes.resolve_portable_model("model_studio_api", fal_id, source_mode="fal_api", options=OPTIONS),
                ms_id,
            )
            with self.assertRaises(ValueError):
                model_routes.resolve_portable_model(
                    "model_studio_api", fal_id, source_mode="fal_api", options=OPTIONS, reference_videos=1,
                )
        self.assertEqual(media_disclosure.ROUTES["ALIBABA"], "inline")
        self.assertIn("Alibaba Model Studio", str(media_disclosure.stop_note("model_studio_api")))
        entries = model_options("VIDEO", [], {})
        hw = [(e["mode"], rate_note(e["mode"], e["id"], "720p")) for e in entries if e["name"] == "HappyWan"]
        self.assertEqual({mode for mode, _note in hw}, {"fal_api", "model_studio_api", "higgsfield_api"})
        ms_entry = next(e for e in entries if e["mode"] == "model_studio_api" and e["id"] == "happywan")
        self.assertRegex(picker_note(dict(ms_entry, account="Studio SG")),
                         r"^Alibaba Model Studio · Studio SG · ≈ \$0\.10?/s at 720p$")

    def test_connection_sheet_wipes_key_on_workspace_or_region_change_and_requires_workspace(self):
        import importlib
        from types import SimpleNamespace
        import notices_fakes
        import angelo_agent
        from angelo_agent import api_connections, provider_registry, saved_keys_ui, ui_kit_field as field

        before = dict(sys.modules)
        before_attrs = dict(angelo_agent.__dict__)
        modules, _ = notices_fakes.build()
        with patch.dict(sys.modules, modules):
            try:
                sys.modules.pop("angelo_agent.providers_sheet", None)
                with tempfile.TemporaryDirectory() as tmp:
                    store = connections.ConnectionStore(tmp)
                    calls = []
                    fake_ui = SimpleNamespace(
                        connections=lambda: store, methods=provider_registry.methods,
                        spec_for=provider_registry.spec_for, clean_key=api_connections.clean_key,
                        shown=str, connection_status=lambda _r: "Configured", connection_ready=lambda _r: True,
                        _api_connections=SimpleNamespace(running=set()),
                        _authentication=SimpleNamespace(running=set(), status={}),
                    )
                    stubs = {
                        "angelo_agent.ui": fake_ui,
                        "angelo_agent.saved_keys_ui": SimpleNamespace(
                            is_remembered=lambda _i: True, available=lambda: True, TEXT=saved_keys_ui.TEXT),
                        "angelo_agent.connection_access": SimpleNamespace(personal_refusal_now=lambda: None),
                    }
                    with patch.dict(sys.modules, stubs), \
                            patch.multiple(angelo_agent, create=True, **{k.split(".")[1]: v for k, v in stubs.items()}):
                        mod = importlib.import_module("angelo_agent.providers_sheet")
                        mod.bpy.ops.angelo.new_connection = lambda *a, **k: (calls.append((a, k)), {'FINISHED'})[1]
                        host = SimpleNamespace(redraw=lambda: None, close=lambda *_a: None, after=lambda *_a: None)
                        sheet = mod.ConnectionSheet(group=GENAI, provider="ALIBABA", method="API_KEY")
                        # Submitting without workspace ID is refused before calling new_connection.
                        field.paste(sheet.key, KEY)
                        sheet.submit(host)
                        self.assertEqual(sheet.status[0], "error")
                        self.assertEqual(calls, [])
                        # Valid workspace binds exact regional destination; changing region wipes key.
                        sheet.workspace.text = WORKSPACE
                        self.assertEqual((sheet.key.text, sheet._key_route), ("", None))
                        field.paste(sheet.key, KEY)
                        self.assertEqual(sheet._key_route["destination"], BASE)
                        sheet.act("region", "us-east-1", host)
                        self.assertEqual((sheet.region, sheet.key.text, sheet._key_route), ("us-east-1", "", None))
                        # Re-enter key for us-east-1, then edit workspace ID -> wipes key immediately.
                        field.paste(sheet.key, KEY)
                        self.assertEqual(sheet._key_route["destination"],
                                         f"https://{WORKSPACE}.us-east-1.maas.aliyuncs.com/api/v1")
                        sheet.workspace.text = "llm-other999"
                        self.assertEqual((sheet.key.text, sheet._key_route), ("", None))
            finally:
                for name in list(sys.modules):
                    if name.startswith("angelo_agent.") and name not in before:
                        sys.modules.pop(name, None)
                for name, mod_obj in before.items():
                    if name.startswith("angelo_agent.") and sys.modules.get(name) is not mod_obj:
                        sys.modules[name] = mod_obj
                for k in list(angelo_agent.__dict__):
                    if k not in before_attrs:
                        delattr(angelo_agent, k)
                for k, v in before_attrs.items():
                    if angelo_agent.__dict__.get(k) is not v:
                        setattr(angelo_agent, k, v)


if __name__ == "__main__":
    unittest.main()
