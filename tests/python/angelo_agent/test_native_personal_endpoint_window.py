# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test connection reads a personal server's context window from the server's own API (endpoint_check_window.py).

Covers each server's documented answer (Ollama /api/ps and /api/show, LM Studio /api/v0/models, llama.cpp /props,
vLLM's max_model_len), what the context check concludes from it (enough, too short, the model's own maximum too
short) without the minutes-long request, the fallback to measuring when a server doesn't say, and Ollama's implied
":latest" tag in the model list check. Local fake servers only; their numbers are made up and no server or model is
special-cased beyond its published API.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import (custom_endpoints, endpoint_check, endpoint_check_context,  # noqa: E402
                          endpoint_check_window)

MODEL = "family-c"
TOKENS = 20000


def ollama(served=None, maximum=None, name=MODEL + ":latest"):
    loaded = [{"name": name, "model": name, "context_length": served}] if served else []
    return {"/api/ps": {"models": loaded},
            "/api/show": {"model_info": {"general.architecture": "family", "family.context_length": maximum}}
            if maximum else {"model_info": {}}}


def lm_studio(served=None, maximum=None):
    return {"/api/v0/models": {"data": [{"id": "other", "max_context_length": 1},
                                        {"id": MODEL, "loaded_context_length": served, "max_context_length": maximum}]}}


class _Server(BaseHTTPRequestHandler):
    """A fake model server: ``reports`` maps a path to the JSON it answers; every model request is counted one token
    per 4 characters, with or without usage (``counts``)."""
    protocol_version = "HTTP/1.1"
    reports, counts, listed, requests = {}, True, [MODEL], []

    def log_message(self, *args):
        pass

    def _send(self, status, body, kind="application/json"):
        data = body.encode()
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        _Server.requests.append(("GET", self.path))
        if self.path in self.reports:
            return self._send(200, json.dumps(self.reports[self.path]))
        if self.path == "/v1/models":
            return self._send(200, json.dumps({"data": [{"id": n} for n in self.listed]}))
        self._send(404, "{}")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        _Server.requests.append(("POST", self.path))
        if self.path in self.reports:
            return self._send(200, json.dumps(self.reports[self.path]))
        if "input" not in body and "messages" not in body:
            return self._send(404, "{}")
        prompt = body["messages"][0]["content"] if "messages" in body else body["input"][0]["content"]
        tokens = len(prompt) // 4 + 7
        if "messages" in body:
            usage = {"usage": {"input_tokens": tokens, "output_tokens": 1}} if self.counts else {}
            events = [{"type": "message_start", "message": usage},
                      {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ok"}}]
        else:
            events = [{"type": "response.output_text.delta", "delta": "ok"}]
            if self.counts:
                events.append({"type": "response.completed", "response": {"usage": {"input_tokens": tokens}}})
        self._send(200, "".join("data: %s\n\n" % json.dumps(e) for e in events), "text/event-stream")


class _Case(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.root = "http://127.0.0.1:%d" % self.server.server_address[1]
        _Server.reports, _Server.counts, _Server.listed, _Server.requests = {}, True, [MODEL], []

    def opener(self):
        return endpoint_check.urllib.request.build_opener(endpoint_check.urllib.request.ProxyHandler({}))

    def endpoint(self, format_id="openai-responses", model=MODEL):
        path = "/v1" if format_id == "openai-responses" else ""
        return custom_endpoints.endpoint({"id": "0f1e2d3c4b5a69788796a5b4c3d2e1f0", "name": "Box", "baseUrl": self.root,
                                          "formats": {format_id: {"path": path}}, "credential": "none",
                                          "models": [{"id": model, "format": format_id}]}, "personal")

    def finding(self, format_id="openai-responses", model=MODEL):
        endpoint = self.endpoint(format_id, model)
        ask = endpoint_check_window.asker(self.opener(), endpoint, format_id, "")
        send = endpoint_check_context.sender(self.opener(), endpoint, format_id, "", model)
        return endpoint_check_context.finding(send, format_id, model, TOKENS, "OpenAI",
                                              lambda: endpoint_check_window.read(ask, model))

    def model_requests(self):
        return [r for r in _Server.requests if r[1] in ("/v1/responses", "/v1/messages")]


class WindowTests(_Case):
    def test_each_servers_own_answer(self):
        for reports, window in ((ollama(65536, 131072), (65536, 131072)), (lm_studio(32768, 40960), (32768, 40960)),
                                ({"/props": {"default_generation_settings": {"n_ctx": 8192}}}, (8192, None))):
            _Server.reports = reports
            ask = endpoint_check_window.asker(self.opener(), self.endpoint(), "openai-responses", "")
            found = endpoint_check_window.read(ask, MODEL)
            self.assertEqual((found.served, found.maximum), window, reports)
        _Server.reports = {"/v1/models": {"data": [{"id": MODEL, "max_model_len": 16384}]}}
        ask = endpoint_check_window.asker(self.opener(), self.endpoint(), "openai-responses", "")
        self.assertEqual(endpoint_check_window.read(ask, MODEL), endpoint_check_window.Window(16384, None))

    def test_a_server_that_doesnt_say_gives_nothing(self):
        for reports in ({}, {"/api/ps": {"models": []}, "/api/show": {}}, {"/api/v0/models": {"data": [{"id": "x"}]}},
                        {"/api/ps": ["not", "a", "dict"]}, {"/props": {"default_generation_settings": {"n_ctx": True}}}):
            _Server.reports = reports
            ask = endpoint_check_window.asker(self.opener(), self.endpoint(), "openai-responses", "")
            self.assertIsNone(endpoint_check_window.read(ask, MODEL), reports)

    def test_a_reported_window_settles_it_without_the_long_request(self):
        _Server.reports = ollama(served=TOKENS * 2)
        found = self.finding()
        self.assertEqual((found.level, found.text.template), ("ok", endpoint_check_context.CONTEXT_SERVED))
        self.assertEqual(found.text.fields["window"], TOKENS * 2)
        self.assertEqual(len(self.model_requests()), 1)   # Only the first, short one, which loads the model.

    def test_a_short_window_says_what_to_set(self):
        for reports in (ollama(served=TOKENS // 2, maximum=TOKENS * 4), lm_studio(served=TOKENS // 2)):
            _Server.reports = reports
            found = self.finding()
            self.assertEqual((found.level, found.text.template), ("error", endpoint_check_context.CONTEXT_SERVED_SHORT))
            self.assertEqual((found.text.fields["window"], found.text.fields["tokens"]), (TOKENS // 2, TOKENS))

    def test_a_model_whose_own_maximum_is_too_short_is_named_as_such(self):
        # Its maximum is the limit, whatever the server serves now or whether the model is loaded.
        for reports in (ollama(maximum=TOKENS - 1), lm_studio(served=TOKENS, maximum=TOKENS - 1)):
            _Server.reports = reports
            found = self.finding()
            self.assertEqual((found.level, found.text.template), ("error", endpoint_check_context.CONTEXT_MODEL_MAX))
            self.assertEqual(found.text.fields["maximum"], TOKENS - 1)

    def test_a_server_without_counts_is_answered_by_its_window(self):
        _Server.counts, _Server.reports = False, lm_studio(served=TOKENS)
        self.assertEqual(self.finding("anthropic-messages").level, "ok")
        _Server.reports = {}
        found = self.finding("anthropic-messages")
        self.assertEqual((found.level, found.text.template), ("warning", endpoint_check_context.CONTEXT_UNKNOWN))

    def test_only_a_maximum_long_enough_still_measures(self):
        _Server.reports = ollama(maximum=TOKENS * 4)   # Not loaded: what it serves is unknown.
        found = self.finding()
        self.assertEqual((found.level, found.text.template), ("ok", endpoint_check_context.CONTEXT_OK))
        self.assertEqual(len(self.model_requests()), 3)

    def test_the_whole_check_asks_the_server(self):
        _Server.reports = ollama(served=TOKENS // 2)
        report = endpoint_check.run(self.endpoint(), "", self.opener(), context_tokens=TOKENS)
        self.assertIn(endpoint_check_context.CONTEXT_SERVED_SHORT, [f.text.template for f in report.findings])


class NameTests(_Case):
    def test_a_name_without_a_tag_is_the_latest_tag(self):
        same = endpoint_check_window.same_model
        self.assertTrue(same("family-c", "family-c:latest"))
        self.assertTrue(same("ns/family-c", "ns/family-c:latest"))
        self.assertTrue(same("family-c:7b", "family-c:7b"))
        self.assertFalse(same("family-c", "family-c:7b"))
        self.assertFalse(same("family-c", "family-d"))
        self.assertFalse(same("", ""))

    def test_the_model_list_check_reads_the_latest_tag(self):
        _Server.listed = [MODEL + ":latest"]
        found = endpoint_check._models_finding(self.opener(), self.endpoint(), "openai-responses", "")
        self.assertEqual(found.text.template, endpoint_check.MODELS_LISTED)
        _Server.listed = [MODEL + ":7b", "other"]
        found = endpoint_check._models_finding(self.opener(), self.endpoint(model="other:latest"), "openai-responses", "")
        self.assertEqual(found.text.template, endpoint_check.MODELS_LISTED)


if __name__ == "__main__":
    unittest.main()
