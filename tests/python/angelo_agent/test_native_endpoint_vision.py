# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vision / image-input capability detection and enforcement for personal and custom model servers.

Covers:
1. Unmapped personal/custom endpoint models default to image-capable (upgrade path from older
   ``personal_endpoints.json`` files and bare OpenAI-compatible servers that omit modality metadata),
   while explicit ``images: false`` and text-only mapped profiles (e.g. ``deepseek-v4-pro``) stay text-only.
2. Server metadata readers in ``endpoint_capabilities``: Strata (``/v1/models`` ``architecture.input_modalities``
   and ``/props`` ``modalities.vision``), Ollama (``/api/show`` ``capabilities`` and ``model_info``),
   LM Studio v1 (``/api/v1/models`` ``capabilities.vision`` even with ``type: "llm"``) and v0
   (``/api/v0/models`` ``type: "vlm"|"llm"``), llama.cpp (``/props`` ``modalities.vision``),
   and OpenRouter / vLLM / generic ``input_modalities``, ``modalities``, ``architecture.modality``.
3. ``endpoint_discovery.models`` captures advertised vision flags in a single GET ``/v1/models``,
   and ``personal_endpoints.describe`` persists explicit booleans while omitting unknown entries.
4. ``endpoint_check.run`` detects vision via cached probes, emits ``VISION_OK`` / ``VISION_TEXT_ONLY``,
   and ``personal_endpoint_ui.pump`` refreshes open catalogs, chats, and idle warm providers when a
   server's live vision state changes.
5. Full chat enforcement: ``codex_text.model_allows_images``, ``codex_text.filter_image_tools``,
   ``providers.tool_content`` (native ``angelo_view`` images), and ``CodexProvider._run_turn``
   (pasted/attached reference images) allow images on vision-capable local models (e.g. Strata
   ``Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS``) and refuse/filter them on detected text-only local models.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import base64
import host_waits
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import (codex_text, custom_endpoints, endpoint_capabilities, endpoint_check,  # noqa: E402
                          endpoint_connections, endpoint_discovery, endpoint_ui, opencode_provider, opencode_session,
                          personal_endpoint_ui, personal_endpoints, providers)
from angelo_agent.endpoint_connections import mode_for  # noqa: E402
from angelo_agent.protocol import RpcError  # noqa: E402
from angelo_agent.provider_registry import spec_for  # noqa: E402

ID = "1a2b3c4d5e6f708192a3b4c5d6e7f809"
QWEN_STRATA = "Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS"
PNG_1X1 = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=")


class CapabilityParserTests(unittest.TestCase):
    def test_strata_and_openai_compatible_v1_models_entries(self):
        strata_v1 = {
            "object": "list",
            "data": [{
                "id": QWEN_STRATA,
                "object": "model",
                "owned_by": "strata",
                "max_model_len": 160000,
                "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
            }, {
                "id": "text-only-strata",
                "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
            }, {
                "id": "bare-model",
            }],
        }
        self.assertEqual(endpoint_capabilities.from_models_list(strata_v1),
                         {QWEN_STRATA: True, "text-only-strata": False})
        self.assertTrue(endpoint_capabilities.images_from_model_entry(
            {"id": "or-vl", "architecture": {"modality": "text+image->text"}}))
        self.assertFalse(endpoint_capabilities.images_from_model_entry(
            {"id": "or-text", "architecture": {"modality": "text->text"}}))
        self.assertTrue(endpoint_capabilities.images_from_model_entry(
            {"id": "vllm-vl", "input_modalities": ["text", "image"]}))
        self.assertFalse(endpoint_capabilities.images_from_model_entry(
            {"id": "vllm-text", "inputModalities": ["text"]}))
        self.assertIsNone(endpoint_capabilities.images_from_model_entry(
            {"id": "empty-caps", "input_modalities": [], "capabilities": []}))

    def test_lm_studio_v1_and_v0_shapes(self):
        # LM Studio v1 uses type="llm" even when capabilities.vision is True.
        v1 = {"models": [
            {"type": "llm", "key": "qwen/qwen4-35b-a3b", "capabilities": {"vision": True, "trained_for_tool_use": True},
             "loaded_instances": [{"id": "qwen/qwen4-35b-a3b"}]},
            {"type": "llm", "key": "qwen/qwen3-8b", "capabilities": {"vision": False}},
        ]}
        self.assertTrue(endpoint_capabilities.from_lm_studio_v1(v1, "qwen/qwen4-35b-a3b"))
        self.assertFalse(endpoint_capabilities.from_lm_studio_v1(v1, "qwen/qwen3-8b"))
        self.assertIsNone(endpoint_capabilities.from_lm_studio_v1(v1, "missing"))

        v0 = {"data": [{"id": "vl-model", "type": "vlm"}, {"id": "text-model", "type": "llm"}]}
        self.assertTrue(endpoint_capabilities.from_lm_studio_v0(v0, "vl-model"))
        self.assertFalse(endpoint_capabilities.from_lm_studio_v0(v0, "text-model"))

    def test_llama_cpp_and_strata_props(self):
        self.assertTrue(endpoint_capabilities.from_props({"modalities": {"vision": True, "audio": False}}))
        self.assertFalse(endpoint_capabilities.from_props({"modalities": {"vision": False}}))
        self.assertIsNone(endpoint_capabilities.from_props({"default_generation_settings": {"n_ctx": 65536}}))

    def test_ollama_show_capabilities_and_legacy_model_info(self):
        self.assertTrue(endpoint_capabilities.from_ollama_show({"capabilities": ["completion", "vision", "tools"]}))
        self.assertFalse(endpoint_capabilities.from_ollama_show({"capabilities": ["completion", "tools"]}))
        self.assertTrue(endpoint_capabilities.from_ollama_show(
            {"model_info": {"qwen2vl.vision.block_count": 32, "qwen2vl.context_length": 131072}}))
        self.assertIsNone(endpoint_capabilities.from_ollama_show(
            {"model_info": {"llama.context_length": 131072}}))

    def test_capabilities_list_type_llm_exact_match_and_props_model_guard(self):
        # Non-dict capabilities list ["tools"] must not hide input_modalities=["text", "image"].
        self.assertTrue(endpoint_capabilities.images_from_model_entry(
            {"id": "vl", "capabilities": ["tools"], "input_modalities": ["text", "image"]}))
        self.assertIsNone(endpoint_capabilities.images_from_model_entry(
            {"id": "plain", "capabilities": ["tools"]}))
        self.assertTrue(endpoint_capabilities.images_from_model_entry(
            {"id": "mm", "input_modalities": ["text", "multimodal"]}))

        # /v1/models type="llm" is unknown (None) so /props or LM Studio v1 can still decide.
        self.assertIsNone(endpoint_capabilities.images_from_model_entry({"id": "strata-vl", "type": "llm"}))
        self.assertFalse(endpoint_capabilities.images_from_model_entry({"id": "lms0", "type": "llm"}, allow_llm_false=True))

        # Exact model ID beats :latest alias match.
        listed = {"data": [
            {"id": "qwen:latest", "input_modalities": ["text"]},
            {"id": "qwen", "input_modalities": ["text", "image"]},
        ]}
        self.assertTrue(endpoint_capabilities._from_models_payload(listed, "qwen"))
        self.assertFalse(endpoint_capabilities._from_models_payload(listed, "qwen:latest"))

        # /props with mismatched model_alias/model_path is ignored; matching alias or .gguf stem is accepted.
        self.assertIsNone(endpoint_capabilities.from_props(
            {"model_alias": "llama-3-8b", "modalities": {"vision": False}}, model="qwen4-vl"))
        self.assertTrue(endpoint_capabilities.from_props(
            {"model_alias": "default", "model_path": "/models/Qwen4-35B.gguf", "modalities": {"vision": True}},
            model="Qwen4-35B"))

        # Model-specific endpoints run before server-global /props in read().
        def ask(path, body=None):
            if path == "/v1/models":
                return {"data": [{"id": "text-only", "type": "llm"}]}
            if path == "/api/ps":
                return {"models": [{"name": "text-only"}]}
            if path == "/api/show":
                return {"capabilities": ["completion", "tools"]}
            if path == "/props":
                return {"modalities": {"vision": True}}
            return None

        self.assertFalse(endpoint_capabilities.read(ask, "text-only"))


class _FakeVisionServer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    reports = {}
    v1_models = []
    requests = []

    def log_message(self, *args):
        pass

    def _send(self, status, body, kind="application/json"):
        data = body.encode()
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        _FakeVisionServer.requests.append(("GET", self.path))
        if self.path in self.reports:
            return self._send(200, json.dumps(self.reports[self.path]))
        if self.path == "/v1/models":
            return self._send(200, json.dumps({"object": "list", "data": self.v1_models}))
        self._send(404, "{}")

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        _FakeVisionServer.requests.append(("POST", self.path, body.get("model")))
        if self.path == "/api/show" and "/api/show" in self.reports:
            table = self.reports["/api/show"]
            return self._send(200, json.dumps(table.get(body.get("model"), {})))
        if self.path != "/v1/responses":
            return self._send(404, "{}")
        text = json.dumps(body.get("input"))
        answered = "function_call_output" in text
        if body.get("tools") and not answered:
            events = [{"type": "response.output_item.done", "item": {
                "type": "function_call", "call_id": "c1", "name": "angelo_check", "arguments": '{"ok": true}'}}]
        else:
            events = [{"type": "response.output_text.delta", "delta": "%d\n" % n} for n in range(1, 15)]
        events.append({"type": "response.completed", "response": {"status": "completed",
                                                                  "usage": {"input_tokens": len(text) // 4 + 7}}})
        self._send(200, "".join("data: %s\n\n" % json.dumps(e) for e in events), "text/event-stream")


class ServerVisionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeVisionServer)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.root = "http://127.0.0.1:%d" % self.server.server_address[1]
        _FakeVisionServer.reports = {}
        _FakeVisionServer.v1_models = []
        _FakeVisionServer.requests = []
        self.addCleanup(endpoint_capabilities.clear_detected)
        self.addCleanup(endpoint_connections.set_personal, ())

    def opener(self):
        return endpoint_check.urllib.request.build_opener(endpoint_check.urllib.request.ProxyHandler({}))

    def test_strata_discovery_and_test_connection_recognize_qwen4_as_vision_capable(self):
        _FakeVisionServer.v1_models = [{
            "id": QWEN_STRATA, "object": "model", "owned_by": "strata", "max_model_len": 160000,
            "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
        }]
        _FakeVisionServer.reports = {
            "/props": {"default_generation_settings": {"n_ctx": 160000}, "modalities": {"vision": True}},
        }
        endpoint_discovery.clear_thread_images()
        state, found = endpoint_discovery.models(self.root, opener=self.opener())
        images = endpoint_discovery.take_thread_images()
        self.assertEqual((state, found), ("done", [QWEN_STRATA]))
        self.assertEqual(images, {QWEN_STRATA: True})
        self.assertEqual(len(_FakeVisionServer.requests), 1, "Find models still sends exactly one GET /v1/models")

        entry = personal_endpoints.describe("Strata", self.root, "openai-responses", found, False, model_images=images)
        self.assertEqual(entry["models"], [{"id": QWEN_STRATA, "format": "openai-responses", "images": True}])
        ep = custom_endpoints.endpoint(entry, source="personal")
        endpoint_connections.set_personal((ep,), True)
        mode = mode_for(ep.id, "openai-responses", personal=True)
        model = spec_for(mode)["models"][0]
        self.assertTrue(model["images"])
        self.assertTrue(codex_text.model_allows_images(spec_for(mode)["models"], QWEN_STRATA, mode))

        report = endpoint_check.run(ep, "", self.opener(), context_tokens=65536)
        self.assertTrue(report.ok)
        self.assertIn((QWEN_STRATA, True), report.detected_images)
        self.assertIn(endpoint_check.VISION_OK, [f.text.template for f in report.findings])

    def test_ollama_mixed_vision_and_text_only_models_detected_during_test_connection(self):
        _FakeVisionServer.v1_models = [{"id": "qwen2.5vl:7b"}, {"id": "qwen3:8b"}]
        _FakeVisionServer.reports = {
            "/api/ps": {"models": [
                {"name": "qwen2.5vl:7b", "context_length": 65536},
                {"name": "qwen3:8b", "context_length": 65536},
            ]},
            "/api/show": {
                "qwen2.5vl:7b": {"capabilities": ["completion", "vision", "tools"],
                                 "model_info": {"qwen2vl.context_length": 131072}},
                "qwen3:8b": {"capabilities": ["completion", "tools"],
                             "model_info": {"qwen3.context_length": 131072}},
            },
        }
        entry = personal_endpoints.describe("Ollama", self.root, "openai-responses",
                                            ["qwen2.5vl:7b", "qwen3:8b"], False)
        self.assertNotIn("images", entry["models"][0])
        ep = custom_endpoints.endpoint(entry, source="personal")
        report = endpoint_check.run(ep, "", self.opener(), context_tokens=65536)
        self.assertTrue(report.ok)
        self.assertEqual(dict(report.detected_images), {"qwen2.5vl:7b": True, "qwen3:8b": False})
        templates = [(f.level, f.text.template, f.text.fields.get("model")) for f in report.findings]
        self.assertIn(("ok", endpoint_check.VISION_OK, "qwen2.5vl:7b"), templates)
        self.assertIn(("warning", endpoint_check.VISION_TEXT_ONLY, "qwen3:8b"), templates)

    def test_legacy_saved_personal_endpoint_without_images_key_allows_vision_immediately(self):
        legacy = {
            "id": ID, "name": "Strata", "baseUrl": self.root, "server": "other",
            "formats": {"openai-responses": {"path": "/v1"}}, "credential": "none",
            "models": [{"id": QWEN_STRATA, "format": "openai-responses"}],
        }
        ep = custom_endpoints.endpoint(legacy, source="personal")
        self.assertIsNone(ep.models[0].images)
        endpoint_connections.set_personal((ep,), True)
        mode = mode_for(ep.id, "openai-responses", personal=True)
        models = spec_for(mode)["models"]
        self.assertTrue(models[0]["images"])
        self.assertTrue(codex_text.model_allows_images(models, QWEN_STRATA, mode))
        sample_tools = [{"name": "angelo_view"}, {"name": "angelo_scene_object"}]
        self.assertEqual(codex_text.filter_image_tools(sample_tools, images=True), sample_tools)


class ProviderAndLiveRefreshTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        self.addCleanup(personal_endpoint_ui.close)
        self.addCleanup(endpoint_capabilities.clear_detected)

    def _controller(self, mode, model_id, models, img_path):
        return SimpleNamespace(
            state={"provider": mode, "options": {"model": model_id}},
            settings={"model": model_id},
            models=models,
            turn_options={"model": model_id},
            turn_attachments=[{"id": "ref_1", "mime": "image/png", "path": str(img_path)}],
            cancelled=False,
            request_path=None,
            workspace=Path(self.folder),
        )

    def test_providers_allow_viewport_views_and_pasted_screenshots_on_vision_local_model_and_block_text_only(self):
        img = Path(self.folder) / "shot.png"
        img.write_bytes(PNG_1X1)
        ep = custom_endpoints.endpoint({
            "id": ID, "name": "Strata", "baseUrl": "http://127.0.0.1:8080", "server": "other",
            "formats": {"openai-responses": {"path": "/v1"}}, "credential": "none",
            "models": [
                {"id": QWEN_STRATA, "format": "openai-responses", "images": True},
                {"id": "text-only-local", "format": "openai-responses", "images": False},
            ],
        }, source="personal")
        endpoint_connections.set_personal((ep,), True)
        self.addCleanup(endpoint_connections.set_personal, ())
        mode = mode_for(ep.id, "openai-responses", personal=True)
        models = spec_for(mode)["models"]

        # Vision-capable local model: angelo_view packs image and _run_turn accepts pasted screenshot.
        vision_ctrl = self._controller(mode, QWEN_STRATA, models, img)
        view_result = {"views": [{"name": "FRONT", "mime": "image/png", "path": str(img)}]}
        with patch.object(providers.request_path, "codex_result_images",
                          return_value=[{"type": "inputImage", "imageUrl": "data:image/png;base64,AA=="}]):
            packed = providers.tool_content(vision_ctrl, "angelo_view", view_result)
        self.assertTrue(any(item.get("type") == "inputImage" for item in packed))

        provider = providers.CodexProvider(vision_ctrl, vision_ctrl.settings)
        with patch.object(providers.codex_attempts, "begin", return_value="a1"), \
                patch.object(providers.codex_attempts, "run", return_value=("completed", 1)) as run_turn, \
                patch.object(providers.request_path, "codex_inputs",
                             return_value=[{"type": "localImage", "path": str(img)}]), \
                patch.object(providers.codex_connect, "turn_affinity_key", return_value=None):
            status, _ = provider._run_turn(vision_ctrl, "th_1", "inspect this", None, vision_ctrl.turn_attachments)
        self.assertEqual(status, "completed")
        self.assertTrue(any(i.get("type") == "localImage" for i in run_turn.call_args.args[4]["input"]))

        # Explicitly text-only local model: angelo_view and pasted screenshots are still cleanly refused.
        text_ctrl = self._controller(mode, "text-only-local", models, img)
        with self.assertRaisesRegex(ValueError, "image-capable model"):
            providers.tool_content(text_ctrl, "angelo_view", view_result)
        text_provider = providers.CodexProvider(text_ctrl, text_ctrl.settings)
        with patch.object(providers.codex_attempts, "begin", return_value="a2"):
            with self.assertRaisesRegex(RpcError, "doesn't advertise image input"):
                text_provider._run_turn(text_ctrl, "th_2", "inspect this", None, text_ctrl.turn_attachments)

    def test_live_test_connection_updates_vision_state_and_resets_idle_provider(self):
        closed = threading.Event()
        fake_provider = SimpleNamespace(close=closed.set)
        entry = personal_endpoints.describe("Strata", "http://127.0.0.1:8080", "openai-responses",
                                            [QWEN_STRATA], False, model_images={QWEN_STRATA: False})
        personal_endpoints.add(self.folder, entry)
        mode = mode_for(entry["id"], "openai-responses", personal=True)
        conn_id = endpoint_connections.personal_connection_id(mode)
        controller = SimpleNamespace(
            state={"connection_id": conn_id, "provider": mode}, models=[], busy=False,
            provider=fake_provider, _next_binding=None, selection_connection_id=None,
        )
        fake_catalogs = SimpleNamespace(entries={conn_id: [{"id": QWEN_STRATA, "images": False}]})
        fake_ui = SimpleNamespace(
            _memory_keys={}, _controllers={"c1": controller}, _catalogs=fake_catalogs,
            connection_in_use=lambda _i: False, connection_directory=lambda: self.folder,
            replace_connection_key=lambda rec, key: None,
        )
        with patch.object(personal_endpoint_ui, "_ui", lambda: fake_ui), \
                patch.object(personal_endpoint_ui, "_vault", lambda: None), \
                patch.object(personal_endpoint_ui, "_policy_allows", lambda: True):
            personal_endpoint_ui.refresh(fake_ui, force=True)
            self.assertFalse(spec_for(mode)["models"][0]["images"])
            # User restarts Strata with vision enabled and runs Test connection -> report carries (model, True).
            report = endpoint_check.Report((), detected_images=((QWEN_STRATA, True),))
            with personal_endpoint_ui._lock:
                personal_endpoint_ui._finished.append(("check", entry["id"], report))
            personal_endpoint_ui.pump()
            self.assertTrue(spec_for(mode)["models"][0]["images"])
            self.assertTrue(fake_catalogs.entries[conn_id][0]["images"])
            self.assertTrue(controller.models[0]["images"])
            self.assertIsNone(controller.provider)
            self.assertTrue(closed.wait(host_waits.CAP_S))

            # Persisted in personal_endpoints.json: survives a simulated restart (in-memory cache cleared).
            endpoint_capabilities.clear_detected()
            personal_endpoint_ui.refresh(fake_ui, force=True)
            self.assertTrue(spec_for(mode)["models"][0]["images"])

    def test_org_custom_endpoint_vision_detection_and_personal_prune_isolation(self):
        org_ep = custom_endpoints.endpoint({
            "id": ID, "name": "Org Strata", "baseUrl": "https://gateway.example.com", "server": "other",
            "formats": {"openai-responses": {"path": "/v1"}}, "credential": "none",
            "models": [{"id": QWEN_STRATA, "format": "openai-responses"}],
        }, source="console")
        mode = mode_for(org_ep.id, "openai-responses", personal=False)
        fake_ui = SimpleNamespace(_memory_keys={}, _controllers={}, _catalogs=None)
        self.addCleanup(endpoint_ui.close)
        self.addCleanup(endpoint_connections.set_current, ())
        endpoint_connections.set_current((org_ep,), True)
        report = endpoint_check.Report((), detected_images=((QWEN_STRATA, False),))
        with patch.object(endpoint_ui, "_ui", lambda: fake_ui):
            with endpoint_ui._lock:
                endpoint_ui._finished.append((org_ep.id, report))
            endpoint_ui.pump()
        self.assertFalse(spec_for(mode)["models"][0]["images"])
        # Updating personal endpoints must not wipe organization endpoint detected vision.
        endpoint_connections.set_personal((), True)
        self.assertFalse(spec_for(mode)["models"][0]["images"])

    def test_opencode_per_model_image_capability_and_turn_enforcement(self):
        values = [{"id": "model", "category": "model", "type": "select", "currentValue": "local/text-only",
                   "options": [
                       {"value": "local/vl", "name": "Local VL", "input_modalities": ["text", "image"]},
                       {"value": "local/text-only", "name": "Local Text", "input_modalities": ["text"]},
                       {"value": "local/unknown", "name": "Local Unknown"},
                   ]}]
        models = {m["id"]: m["images"] for m in opencode_session.catalog(values, True)}
        self.assertEqual(models, {"local/vl": True, "local/text-only": False, "local/unknown": True})
        self.assertEqual({m["id"]: m["images"] for m in opencode_session.catalog(values, False)},
                         {"local/vl": False, "local/text-only": False, "local/unknown": False})

        provider = opencode_provider.OpenCodeProvider(SimpleNamespace(state={}, settings={}), {})
        provider._images = True
        provider._model_images = False
        owner = SimpleNamespace(controller=SimpleNamespace(state={}, settings={}, workspace=Path(self.folder)))
        with patch.object(provider, "_admit", return_value=None):
            with self.assertRaisesRegex(RpcError, "does not accept images"):
                provider._turn("s1", "hi", references=({"id": "r1"},), owner=owner)

    def test_manual_per_model_vision_override_persists_and_refreshes(self):
        """angelo-requests#6: manual per-model Vision toggle overrides auto-detection and persists."""
        from angelo_agent import grant_guard
        entry = personal_endpoints.describe("Local", "http://127.0.0.1:8080", "openai-responses",
                                            [QWEN_STRATA], False, model_images={QWEN_STRATA: False})
        personal_endpoints.add(self.folder, entry)
        mode = mode_for(entry["id"], "openai-responses", personal=True)
        fake_ui = SimpleNamespace(_memory_keys={}, _controllers={}, _catalogs=None,
                                  connection_directory=lambda: self.folder)
        self.addCleanup(personal_endpoint_ui.close)
        with patch.object(personal_endpoint_ui, "_ui", lambda: fake_ui), \
                patch.object(personal_endpoint_ui, "_policy_allows", lambda: True), \
                patch.object(personal_endpoint_ui, "_vault", lambda: None):
            personal_endpoint_ui.refresh(fake_ui, force=True)
            self.assertFalse(spec_for(mode)["models"][0]["images"])
            self.assertTrue(personal_endpoint_ui.set_model_images(entry["id"], QWEN_STRATA, True))
            self.assertTrue(spec_for(mode)["models"][0]["images"])
            # Survives restart (cleared in-memory detection cache).
            endpoint_capabilities.clear_detected()
            personal_endpoint_ui.refresh(fake_ui, force=True)
            self.assertTrue(spec_for(mode)["models"][0]["images"])
            self.assertFalse(personal_endpoint_ui.set_model_images(entry["id"], QWEN_STRATA, False))
            self.assertFalse(spec_for(mode)["models"][0]["images"])


if __name__ == "__main__":
    unittest.main()
