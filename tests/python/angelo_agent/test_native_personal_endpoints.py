# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Personal model servers: a server the person adds on their own network as a coding connection (ai_providers.rst).

Covers personal modes and specs in endpoint_connections.py, the policy (AllowPersonalConnections refuses them; no seat
needed), the Codex and Claude Code launches, usage reports (never the organization's), personal_endpoints.py (the
file), endpoint_discovery.py and endpoint_check_context.py against local fake servers, and personal_endpoint_ui.py
with a stand-in ui and key store. No real server or provider is contacted. The servers here are fakes whose token
counts follow a made-up rule; nothing is shaped by one server or model.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import os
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
import platform_env  # noqa: E402
from angelo_agent import (custom_endpoints, endpoint_check, endpoint_check_context, endpoint_connections,  # noqa: E402
                          endpoint_discovery, endpoint_routes, kept_state, managed_policy, personal_endpoints,
                          team_network, team_runtime, team_usage_reports)
from angelo_agent.endpoint_connections import ENV_KEY, mode_for  # noqa: E402
from angelo_agent.protocol import RpcError  # noqa: E402
from angelo_agent.provider_registry import organization_mode, spec_for  # noqa: E402
from angelo_agent.runtime_launch import codex_command  # noqa: E402

ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
KEY = "lm-local-" + "k" * 24


def entry(**changes):
    value = {"id": ID, "name": "Workshop box", "baseUrl": "http://localhost:11434",
             "formats": {"openai-responses": {"path": "/v1"}}, "credential": "none",
             "models": [{"id": "family-a:7b", "format": "openai-responses"},
                        {"id": "family-b-instruct", "format": "openai-responses"}]}
    value.update(changes)
    return value


def parsed(**changes):
    return custom_endpoints.endpoint(entry(**changes), source="personal")


class Personal:
    """The person's endpoints in this process for one test."""

    def __init__(self, *entries, allowed=True):
        self.endpoints = custom_endpoints.endpoints(list(entries) or [entry()], "personal")[0]
        self.allowed = allowed

    def __enter__(self):
        endpoint_connections.set_personal(self.endpoints, self.allowed)
        return self.endpoints

    def __exit__(self, *exc):
        endpoint_connections.set_personal(())


class ModeTests(unittest.TestCase):
    def test_a_personal_mode_says_so_by_itself(self):
        personal, organization = mode_for(ID, "openai-responses", personal=True), mode_for(ID, "openai-responses")
        self.assertEqual(personal, "endpoint_personal_openai_responses_" + ID)
        self.assertEqual(endpoint_connections.parse_mode(personal), ("openai-responses", ID))
        self.assertEqual(endpoint_connections.parse_mode(organization), ("openai-responses", ID))
        self.assertTrue(endpoint_connections.is_personal(personal))
        self.assertFalse(endpoint_connections.is_personal(organization))
        self.assertFalse(endpoint_connections.is_personal("codex_api"))
        self.assertIsNone(endpoint_connections.parse_mode("endpoint_personal_chat_" + ID))   # No such format.

    def test_personal_is_never_an_organizations_and_needs_no_seat(self):
        mode = mode_for(ID, "openai-responses", personal=True)
        self.assertFalse(organization_mode(mode))
        self.assertTrue(organization_mode(mode_for(ID, "openai-responses")))
        endpoint_connections.set_current((), admitted=False)   # No team, no seat.
        with Personal():
            self.assertTrue(endpoint_connections.admits(mode))
            self.assertFalse(endpoint_connections.admits(mode_for(ID, "openai-responses")))
        with Personal(allowed=False):
            self.assertFalse(endpoint_connections.admits(mode))

    def test_the_spec_resolves_from_the_persons_endpoints_only(self):
        mode = mode_for(ID, "openai-responses", personal=True)
        with Personal():
            spec = spec_for(mode)
            self.assertEqual((spec["name"], spec["base_url"], spec["host"]), ("Workshop box", "http://localhost:11434/v1",
                                                                             "localhost"))
            self.assertTrue(spec["personal_endpoint"])
            self.assertEqual([m["id"] for m in spec["models"]], ["family-a:7b", "family-b-instruct"])
            self.assertTrue(all(m["untested"] for m in spec["models"]))
            self.assertFalse(spec["openai_service"] or spec["web_search"])
            # The same id under an organization's mode is not the person's endpoint.
            self.assertTrue(spec_for(mode_for(ID, "openai-responses"))["removed"])
        removed = spec_for(mode)
        self.assertTrue(removed["removed"] and removed["personal_endpoint"])
        self.assertEqual(endpoint_connections.removed_message(mode), endpoint_connections.PERSONAL_REMOVED)

    def test_records_have_stable_ids_of_their_own(self):
        with Personal() as endpoints:
            records = endpoint_connections.personal_records(endpoints)
        (identity, record), = records.items()
        self.assertEqual(record["mode"], mode_for(ID, "openai-responses", personal=True))
        self.assertTrue(record["personal_endpoint"])
        self.assertEqual(identity, endpoint_connections.personal_connection_id(record["mode"]))
        self.assertNotEqual(identity, endpoint_connections.connection_id("https://c", "o", "u", record["mode"]))

    def test_usage_on_a_persons_server_is_never_reported_to_an_organization(self):
        receipt = {"status": "completed", "route": {"mode": mode_for(ID, "openai-responses", personal=True),
                                                    "requested_model": "family-a:7b"},
                   "phases": {"total_ms": 1200}, "usage": {"input_tokens": 900, "output_tokens": 40}}
        with Personal():
            self.assertIsNone(team_usage_reports.endpoint_entry(receipt))
            self.assertIsNone(team_usage_reports.task_entry(receipt))


class LaunchTests(unittest.TestCase):
    def setUp(self):
        managed_policy.reset(managed_policy.Policy())
        self.addCleanup(managed_policy.reset)

    def launch(self, value, key="", allowed=True):
        mode = mode_for(ID, next(iter(value["formats"])), personal=True)
        from angelo_agent import agent_runtime
        with tempfile.TemporaryDirectory() as state, Personal(value, allowed=allowed), \
                patch.object(agent_runtime, "kind", return_value="bundled"), \
                platform_env.cleared(PATH="/usr/bin", HTTPS_PROXY="http://corp:3128"):
            command, env = codex_command("codex", mode, state, reuse_login=False,
                                         connection_id=endpoint_connections.personal_connection_id(mode), api_key=key)
        return mode, command, env, dict(item.split("=", 1) for item in command[command.index("-c"):][1::2])

    def test_a_keyless_server_gets_no_key_and_only_its_own_host(self):
        mode, command, env, pairs = self.launch(entry())
        provider = lambda key: json.loads(pairs[f"model_providers.{mode}.{key}"])  # noqa: E731
        self.assertEqual(provider("base_url"), "http://localhost:11434/v1")
        self.assertEqual(provider("wire_api"), "responses")
        self.assertNotIn(f"model_providers.{mode}.env_key", pairs)
        self.assertNotIn(ENV_KEY, env)
        self.assertEqual(env["NO_PROXY"], "localhost")
        self.assertEqual(env["HTTPS_PROXY"], team_network.REFUSING_PROXY)
        self.assertEqual(json.loads(pairs["model"]), "family-a:7b")
        # Codex compacts within the window Test connection checks the server holds, never its 272K guess.
        self.assertEqual(int(pairs["model_context_window"]), endpoint_connections.PERSONAL_CONTEXT["codex"])

    def test_a_keyed_server_gets_its_key_in_the_environment_only(self):
        mode, command, env, pairs = self.launch(entry(credential="member_key", baseUrl="http://192.168.1.20:8000"),
                                                key=KEY)
        self.assertEqual(json.loads(pairs[f"model_providers.{mode}.env_key"]), ENV_KEY)
        self.assertEqual(env[ENV_KEY], KEY)
        self.assertNotIn(KEY, " ".join(command))
        self.assertEqual(env["NO_PROXY"], "192.168.1.20")

    def test_the_policy_refuses_it_as_a_personal_connection(self):
        managed_policy.reset(managed_policy.Policy(allow_personal_connections=False))
        mode = mode_for(ID, "openai-responses", personal=True)
        with Personal(allowed=False):
            with self.assertRaises(RpcError):
                team_runtime.apply_policy({}, mode)
            with self.assertRaises(RpcError):
                team_runtime.apply_endpoint_environment({}, mode, "")
        team_runtime.apply_policy({}, mode_for(ID, "openai-responses"))   # An organization's own: allowed.

    def test_claude_code_on_the_messages_format(self):
        value = entry(formats={"anthropic-messages": {"path": ""}},
                      models=[{"id": "family-a:7b", "format": "anthropic-messages"}])
        mode = mode_for(ID, "anthropic-messages", personal=True)
        with Personal(value):
            env = team_runtime.apply_endpoint_environment({}, mode, "")
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "http://localhost:11434")
        self.assertEqual(env["ANTHROPIC_API_KEY"], endpoint_connections.NO_KEY)   # A placeholder, never a secret.
        self.assertEqual(env["NO_PROXY"], "localhost")
        self.assertTrue(endpoint_connections.claude_window_unknown(mode, "family-a:7b"))   # Keeps the 200K rule.
        # Claude Code is told the window the server is checked to hold.
        self.assertEqual(int(env[endpoint_connections.CLAUDE_CONTEXT_VARIABLE]),
                         endpoint_connections.PERSONAL_CONTEXT["claude"])

    def test_an_organizations_endpoint_gets_no_personal_window(self):
        value = entry(formats={"anthropic-messages": {"path": ""}}, baseUrl="https://llm.example.test",
                      credential="member_key", models=[{"id": "family-a:7b", "format": "anthropic-messages"}])
        endpoint = custom_endpoints.endpoint(value)
        spec = endpoint_connections.build_spec(endpoint, "anthropic-messages")
        self.assertEqual(spec["models"][0]["context_window"], 0)
        self.assertEqual(endpoint_connections.claude_context_environment(spec), {})


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))

    def test_describe_add_load_and_remove(self):
        self.assertEqual(personal_endpoints.load(self.folder)[:2], ((), 0))
        value = personal_endpoints.describe("", "http://localhost:1234/v1/", "openai-responses", ["m-1", "m-2"], False)
        self.assertEqual((value["baseUrl"], value["name"], value["credential"]), ("http://localhost:1234", "localhost",
                                                                                 "none"))
        self.assertEqual(value["formats"], {"openai-responses": {"path": "/v1"}})
        endpoint_id = personal_endpoints.add(self.folder, value)
        messages = personal_endpoints.describe("Box", "http://10.0.0.7:8000", "anthropic-messages", ["m-3"], True)
        personal_endpoints.add(self.folder, messages)
        endpoints, left_out, state = personal_endpoints.load(self.folder)
        self.assertEqual(([e.name for e in endpoints], left_out, state), (["localhost", "Box"], 0, kept_state.OK))
        self.assertEqual(endpoints[1].url("anthropic-messages"), "http://10.0.0.7:8000")   # Claude Code adds /v1/messages.
        self.assertEqual(endpoints[1].credential, "member_key")
        self.assertTrue(personal_endpoints.remove(self.folder, endpoint_id))
        self.assertFalse(personal_endpoints.remove(self.folder, endpoint_id))
        self.assertEqual([e.name for e in personal_endpoints.load(self.folder)[0]], ["Box"])
        stored = json.loads(personal_endpoints.path_in(self.folder).read_text())["endpoints"]
        self.assertEqual(set(stored[0]), {"id", "name", "baseUrl", "server", "formats", "credential", "models"})

    def test_unusable_descriptions(self):
        self.assertIsNone(personal_endpoints.describe("", "https://api.example.com", "openai-responses", ["m"], False))
        self.assertIsNone(personal_endpoints.describe("", "http://localhost:1", "gemini", ["m"], False))
        self.assertIsNone(personal_endpoints.describe("", "http://localhost:1", "openai-responses", [], False))
        self.assertIsNone(personal_endpoints.describe("", "http://localhost:1", "openai-responses", ["a b"], False))

    def test_a_file_from_a_newer_build_keeps_what_this_one_cant_use(self):
        good = personal_endpoints.describe("A", "http://localhost:1", "openai-responses", ["m"], False)
        newer = dict(good, id="1" * 32, formats={"future-format": {}}, models=[{"id": "x", "format": "future-format"}])
        personal_endpoints.path_in(self.folder).write_text(json.dumps({"version": 9, "endpoints": [good, newer]}))
        endpoints, left_out, _state = personal_endpoints.load(self.folder)
        self.assertEqual(([e.name for e in endpoints], left_out), (["A"], 1))
        personal_endpoints.remove(self.folder, good["id"])
        kept = json.loads(personal_endpoints.path_in(self.folder).read_text())["endpoints"]
        self.assertEqual([e["id"] for e in kept], ["1" * 32])   # Another build's entry survives this build's change.

    def test_a_damaged_file_is_kept_aside_before_a_change(self):
        personal_endpoints.path_in(self.folder).write_text("{not json")
        self.assertEqual(personal_endpoints.load(self.folder)[2], kept_state.DAMAGED)
        value = personal_endpoints.describe("A", "http://localhost:1", "openai-responses", ["m"], False)
        personal_endpoints.add(self.folder, value)
        self.assertTrue(any(name.endswith(".unreadable") for name in os.listdir(self.folder)))
        self.assertEqual([e.name for e in personal_endpoints.load(self.folder)[0]], ["A"])

    def test_an_unreadable_file_is_never_written_over(self):
        value = personal_endpoints.describe("A", "http://localhost:1", "openai-responses", ["m"], False)
        with patch.object(kept_state, "read", return_value=(None, kept_state.UNKNOWN)):
            with self.assertRaises(personal_endpoints.StoreError):
                personal_endpoints.add(self.folder, value)
        self.assertFalse(personal_endpoints.path_in(self.folder).exists())

    def test_at_most_eight(self):
        for index in range(personal_endpoints.MAX_ENDPOINTS):
            personal_endpoints.add(self.folder, personal_endpoints.describe(
                "S%d" % index, "http://localhost:%d" % (1000 + index), "openai-responses", ["m"], False))
        with self.assertRaises(ValueError):
            personal_endpoints.add(self.folder, personal_endpoints.describe("X", "http://localhost:9", "openai-responses",
                                                                            ["m"], False))


class _Server(BaseHTTPRequestHandler):
    """A fake model server. Its token count is one per 4 characters of the prompt plus 7 (a made-up tokenizer), cut at
    ``window`` when it truncates, refused over ``window`` when it refuses."""
    protocol_version = "HTTP/1.1"
    behaviour, window, listed, bodies, auth = "ok", 100000, ["m-1", "m-2"], [], []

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
        _Server.auth.append(self.headers.get("authorization"))
        if self.behaviour == "no_list":
            return self._send(404, "{}")
        if self.behaviour == "needs_key" and not self.headers.get("authorization"):
            return self._send(401, json.dumps({"error": "unauthorized"}))
        if self.behaviour == "garbled":
            return self._send(200, "<html>")
        self._send(200, json.dumps({"data": [{"id": n} for n in self.listed] + [{"no": "id"}, {"id": "has space"}]}))

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        _Server.bodies.append(body)
        if "messages" in body:
            prompt = body["messages"][0]["content"]
        else:
            prompt = body["input"][0]["content"]
        tokens = len(prompt) // 4 + 7
        if self.behaviour == "refuse" and tokens + body.get("max_output_tokens", body.get("max_tokens", 0)) > self.window:
            return self._send(400, json.dumps({"error": {"message": "request exceeds the context size"}}))
        if self.behaviour == "truncate":
            tokens = min(tokens, self.window)
        if self.behaviour == "no_usage":
            events = [{"type": "response.output_text.delta", "delta": "ok"}]
        elif "messages" in body:
            events = [{"type": "message_start", "message": {"usage": {"input_tokens": tokens, "output_tokens": 1}}},
                      {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ok"}}]
        else:
            events = [{"type": "response.output_text.delta", "delta": "ok"},
                      {"type": "response.completed", "response": {"usage": {"input_tokens": tokens}}}]
        self._send(200, "".join("data: %s\n\n" % json.dumps(e) for e in events), "text/event-stream")


class _ServerCase(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.root = "http://127.0.0.1:%d" % self.server.server_address[1]
        _Server.behaviour, _Server.window, _Server.bodies, _Server.auth = "ok", 100000, [], []

    def opener(self):
        return endpoint_check.urllib.request.build_opener(endpoint_check.urllib.request.ProxyHandler({}))


class DiscoveryTests(_ServerCase):
    def test_every_listed_model_in_the_servers_order(self):
        self.assertEqual(endpoint_discovery.models(self.root, opener=self.opener()), ("done", ["m-1", "m-2"]))
        self.assertEqual(_Server.auth, [None])   # No key typed: none sent.

    def test_the_key_only_when_typed(self):
        _Server.behaviour = "needs_key"
        state, text = endpoint_discovery.models(self.root, opener=self.opener())
        self.assertEqual((state, text.template), ("failed", endpoint_discovery.KEY_REFUSED))
        self.assertEqual(endpoint_discovery.models(self.root, KEY, opener=self.opener())[0], "done")
        self.assertEqual(_Server.auth[-1], "Bearer " + KEY)

    def test_failures_say_what_to_do(self):
        for behaviour, template in (("no_list", endpoint_discovery.NO_LIST), ("garbled", endpoint_discovery.BAD_REPLY)):
            _Server.behaviour = behaviour
            self.assertEqual(endpoint_discovery.models(self.root, opener=self.opener())[1].template, template)
        _Server.behaviour, _Server.listed = "ok", []
        self.addCleanup(setattr, _Server, "listed", ["m-1", "m-2"])
        self.assertEqual(endpoint_discovery.models(self.root, opener=self.opener())[1].template, endpoint_discovery.EMPTY)
        closed = "http://127.0.0.1:9"
        self.assertEqual(endpoint_discovery.models(closed, opener=self.opener())[1].template,
                         endpoint_discovery.UNREACHABLE)


class ContextTests(_ServerCase):
    def finding(self, format_id="openai-responses", tokens=20000, **server):
        for name, value in server.items():
            setattr(_Server, name, value)
        path = "/v1" if format_id == "openai-responses" else ""
        endpoint = custom_endpoints.endpoint(entry(baseUrl=self.root, formats={format_id: {"path": path}},
                                                   models=[{"id": "m-1", "format": format_id}]), "personal")
        send = endpoint_check_context.sender(self.opener(), endpoint, format_id, "", "m-1")
        return endpoint_check_context.finding(send, format_id, "m-1", tokens, "OpenAI")

    def test_a_server_that_keeps_the_request(self):
        found = self.finding()
        self.assertEqual((found.level, found.text.template), ("ok", endpoint_check_context.CONTEXT_OK))
        sizes = [len(b["input"][0]["content"]) // 4 + 7 for b in _Server.bodies]
        # The long request and its reply fill the context asked, by the server's count, and never overshoot it.
        self.assertLessEqual(sizes[-1], 20000 - endpoint_check_context.REPLY_TOKENS)
        self.assertGreater(sizes[-1], 20000 * 0.97)
        self.assertTrue(all(b["max_output_tokens"] == endpoint_check_context.REPLY_TOKENS for b in _Server.bodies))

    def test_a_server_that_cuts_it_says_how_much_it_kept(self):
        found = self.finding(behaviour="truncate", window=4096)
        self.assertEqual((found.level, found.text.template), ("error", endpoint_check_context.CONTEXT_CUT))
        self.assertEqual(found.text.fields["kept"], 4096)

    def test_a_server_that_refuses_it(self):
        found = self.finding(behaviour="refuse", window=8192)
        self.assertEqual((found.level, found.text.template), ("error", endpoint_check_context.CONTEXT_REFUSED))
        self.assertIn("context size", found.text.fields["message"])

    def test_a_context_exactly_as_long_as_asked_passes(self):
        for tokens in (8192, 20000, 32768):
            found = self.finding(tokens=tokens, behaviour="refuse", window=tokens)
            self.assertEqual(found.level, "ok", tokens)
            self.assertEqual(self.finding(tokens=tokens, behaviour="refuse", window=tokens - 64).level, "error", tokens)

    def test_a_server_without_counts(self):
        found = self.finding(behaviour="no_usage")
        self.assertEqual((found.level, found.text.template), ("warning", endpoint_check_context.CONTEXT_UNKNOWN))

    def test_the_messages_format_counts_too(self):
        self.assertEqual(self.finding("anthropic-messages").level, "ok")
        self.assertEqual(self.finding("anthropic-messages", behaviour="truncate", window=2048).level, "error")

    def test_the_whole_check_includes_it_only_when_asked(self):
        endpoint = custom_endpoints.endpoint(entry(baseUrl=self.root, models=[{"id": "m-1", "format": "openai-responses"}]),
                                             "personal")
        with patch.object(endpoint_check, "check_format", wraps=endpoint_check.check_format) as check:
            endpoint_check.run(endpoint, "", self.opener(), context_tokens=None)
            self.assertIsNone(check.call_args.args[5])
        _Server.behaviour, _Server.window = "truncate", 1000
        report = endpoint_check.run(endpoint, "", self.opener(), context_tokens=8000)
        self.assertIn(endpoint_check_context.CONTEXT_CUT, [f.text.template for f in report.findings])


class PersonalUiTests(unittest.TestCase):
    """personal_endpoint_ui with a stand-in for ui, its key store and the policy."""

    def setUp(self):
        from angelo_agent import endpoint_ui, personal_endpoint_ui
        self.module = personal_endpoint_ui
        self.folder = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        self.ui = SimpleNamespace(_memory_keys={}, _controllers={}, connection_in_use=lambda identity: False,
                                  connection_directory=lambda: self.folder)
        self.ui.replace_connection_key = lambda record, key: self.ui._memory_keys.__setitem__(record["id"], key)
        self.vault = SimpleNamespace(saved={}, loads=[], busy=lambda slot: False, stored={}, state={},
                                     forget=lambda slot: self.vault.saved.pop(slot, None))
        self.vault.save = lambda slot, secret, label: self.vault.saved.__setitem__(slot, secret)
        self.vault.load = lambda slot: self.vault.loads.append(slot)
        self.allowed = True
        self.withdrawn = []
        for target, name, value in ((personal_endpoint_ui, "_ui", lambda: self.ui),
                                    (personal_endpoint_ui, "_vault", lambda: self.vault),
                                    (personal_endpoint_ui, "_policy_allows", lambda: self.allowed),
                                    (endpoint_ui, "withdraw_connection",
                                     lambda ui, identity: self.withdrawn.append(identity))):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(personal_endpoint_ui.close)

    def add(self, key="", **values):
        value = personal_endpoints.describe(values.get("name", "Box"), values.get("address", "http://localhost:11434"),
                                            "openai-responses", ["m-1"], bool(key))
        personal_endpoints.add(self.folder, value)
        self.module.refresh(self.ui)
        return value["id"]

    def test_a_keyless_server_is_ready_at_once_without_a_team(self):
        endpoint_id = self.add()
        (record,) = self.module.records().values()
        self.assertTrue(self.module.ready(record))
        self.assertEqual(str(self.module.status(record)), self.module.READY)
        self.assertIsNone(self.module.send_refusal(record["mode"], record["id"]))
        self.assertEqual(record["endpoint"], endpoint_id)
        self.assertEqual(self.vault.loads, [])   # No key: the key store isn't asked.

    def test_the_policy_turns_them_off_and_ends_what_runs(self):
        self.add()
        (record,) = self.module.records().values()
        self.allowed = False
        self.assertTrue(self.module.refresh(self.ui))
        self.assertFalse(self.module.ready(record))
        self.assertIsNotNone(self.module.send_refusal(record["mode"], record["id"]))
        self.assertIn(record["id"], self.withdrawn)
        self.assertFalse(endpoint_connections.admits(record["mode"]))

    def test_a_saved_key_is_read_once_and_only_along_its_route(self):
        endpoint_id = self.add(key=KEY)
        (record,) = self.module.records().values()
        slot = endpoint_connections.personal_key_identity(endpoint_id)
        self.assertEqual(self.vault.loads, [slot])
        self.assertFalse(self.module.ready(record))
        endpoint = endpoint_connections.find_personal(endpoint_id)
        elsewhere = dict(endpoint_routes.route(endpoint), origin="http://localhost:9999")
        self.assertTrue(self.module.key_loaded(self.ui, slot, "load", "loaded", endpoint_routes.stored(elsewhere, KEY)))
        self.assertFalse(self.module.has_key(endpoint_id))   # Saved for another route: never sent along this one.
        self.module.key_loaded(self.ui, slot, "load", "loaded", endpoint_routes.stored(endpoint_routes.route(endpoint), KEY))
        self.assertTrue(self.module.ready(record))
        self.assertEqual(self.ui._memory_keys[record["id"]], KEY)
        self.module.refresh(self.ui)
        self.assertEqual(self.vault.loads, [slot])   # Asked once.
        self.assertFalse(self.module.key_loaded(self.ui, "another-slot", "load", "loaded", "x"))

    def test_another_windows_change_is_read_and_a_removed_one_ends(self):
        self.add()
        (record,) = self.module.records().values()
        personal_endpoints.remove(self.folder, record["endpoint"])
        self.assertTrue(self.module.refresh(self.ui))
        self.assertEqual(self.module.records(), {})
        self.assertIn(record["id"], self.withdrawn)
        self.assertEqual(str(self.module.send_refusal(record["mode"], record["id"])), endpoint_connections.PERSONAL_REMOVED)

    def test_the_organizations_send_check_hands_personal_modes_over(self):
        from angelo_agent import endpoint_ui
        self.add()
        (record,) = self.module.records().values()
        self.assertIsNone(endpoint_ui.send_refusal(record["mode"], record["id"]))
        self.allowed = False
        self.module.refresh(self.ui)
        self.assertIsNotNone(endpoint_ui.send_refusal(record["mode"], record["id"]))


if __name__ == "__main__":
    unittest.main()
