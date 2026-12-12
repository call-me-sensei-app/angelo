# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One invariant for credential destination binding across every form and restore path.

Covers:
1. Destination normalization (scheme, lowercase host, compressed IP literals, default port stripping,
   trailing slash / personal ``/v1`` root, rejection of userinfo/query/fragment/invalid URLs).
2. Recognizable issuer mismatches rejected BEFORE any outbound HTTP request or subprocess launch.
3. Fixture — personal model server preset and address change (clears key + discovered models + in-flight
   discovery, zero outbound requests to the new address with the old key).
4. Fixture — upgrade with misbound legacy records across built-in providers, personal model servers, and
   organization custom endpoints (requires re-entry, zero outbound requests, NEVER auto-probed).
5. Table test enumerating EVERY credential form and EVERY restore / enforcement path in Angelo.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import importlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core"
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(ADDON), str(HERE)]

import host_waits  # noqa: E402
import notices_fakes  # noqa: E402
from angelo_agent import (  # noqa: E402
    api_connections,
    authentication,
    connection_form,
    connections,
    credential_binding,
    custom_endpoints,
    endpoint_check,
    endpoint_connections,
    endpoint_discovery,
    endpoint_keys,
    endpoint_routes,
    endpoint_ui,
    generative,
    managed_policy,
    personal_endpoint_ui,
    personal_endpoints,
    provider_registry,
    runtime_launch,
    saved_keys_ui,
    shared_keys,
    shared_keys_ui,
    studio_generation,
    ui_kit_field as field,
)
from angelo_agent.provider_registry import CODING, GENAI, HTTP_MODES, SPECS  # noqa: E402
from angelo_agent.saved_keys import account_name, profile_id  # noqa: E402
from test_native_saved_keys import FakeBackend  # noqa: E402
from test_native_saved_keys_ui import FakeUI, settle as settle_saved_keys  # noqa: E402

UI_PATH = ADDON / "angelo_agent/ui.py"
UI_TREE = ast.parse(UI_PATH.read_text(encoding="utf-8"))
HEX = "a" * 32
CONSOLE = "https://console.example.test"


class RecordingResponse(io.BytesIO):
    def __init__(self, payload):
        super().__init__(json.dumps(payload).encode("utf-8"))

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False


class RecordingOpener:
    """Fake urllib opener that records every outbound request without touching the network."""

    def __init__(self, models_by_root=None):
        self.requests = []
        self.models_by_root = dict(models_by_root or {})

    def open(self, request, timeout=None):
        url = request.full_url
        headers = {k.lower(): v for k, v in request.header_items()}
        self.requests.append((url, headers))
        for root, names in self.models_by_root.items():
            if url.startswith(root):
                return RecordingResponse({"data": [{"id": n} for n in names]})
        return RecordingResponse({"data": []})


class FakeVault:
    def __init__(self):
        self.saved = {}
        self.loads = []
        self.forgotten = []
        self.stored = {}
        self.state = {}

    def busy(self, _slot):
        return False

    def load(self, slot, interactive=False):
        self.loads.append((slot, interactive))

    def save(self, slot, value, _label):
        self.saved[slot] = value
        self.stored[slot] = True

    def forget(self, slot):
        self.forgotten.append(slot)
        self.saved.pop(slot, None)
        self.stored[slot] = False


class FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = []
        self.scheduled = []

    def redraw(self):
        self.redraws += 1

    def close(self, how="done"):
        self.closed.append(how)

    def after(self, _seconds, fn):
        self.scheduled.append(fn)


def _org_endpoint(*, source="console", **overrides):
    raw = {
        "id": HEX,
        "name": "Org Model Server",
        "baseUrl": "https://llm.example.test",
        "server": "other",
        "formats": {"openai-responses": {"path": "/v1", "auth": {"header": "Authorization", "scheme": "bearer"}}},
        "credential": "member_key",
        "models": [{"id": "team-gpt", "format": "openai-responses"}],
    }
    raw.update(overrides)
    (ep,), left_out = custom_endpoints.endpoints([raw], source=source)
    assert left_out == 0
    return ep


def _org_view(endpoint, **overrides):
    base = dict(signed_in=True, org_id="org-1", user_id="user-1", seat=True, model_use=True,
                can_generate=True, confirmed_at=100.0, custom_endpoints=(endpoint,),
                endpoints_left_out=0, providers=())
    base.update(overrides)
    return SimpleNamespace(**base)


def _wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("Timed out waiting for background condition")


def _extract_ui_class(name, extra_globals):
    node = next(n for n in UI_TREE.body if isinstance(n, ast.ClassDef) and n.name == name)
    ns = {
        "__name__": "angelo_agent.ui", "__package__": "angelo_agent",
        "Operator": object,
        "StringProperty": lambda **_k: "", "EnumProperty": lambda **_k: "", "BoolProperty": lambda **_k: False,
        "Text": lambda s, **_k: s, "n_": lambda s: s, "rpt_": lambda s: s, "iface_": lambda s, **_k: s,
        "error_message": str, "connection_form": connection_form, "credential_binding": credential_binding,
    }
    ns.update(extra_globals)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(UI_PATH), "exec"), ns)
    return ns[name]


class DestinationNormalizationTests(unittest.TestCase):
    def test_normalization_canonicalizes_and_rejects_ambiguous_urls(self):
        self.assertEqual(credential_binding.normalize_destination("HTTPS://API.OPENAI.COM:443/v1/"),
                         "https://api.openai.com/v1")
        self.assertEqual(credential_binding.normalize_destination("http://LOCALHOST:80/v1/", personal=True, strip_v1=True),
                         "http://localhost")
        self.assertEqual(credential_binding.normalize_destination("http://[0:0:0:0:0:0:0:1]:11434/v1", personal=True, strip_v1=True),
                         "http://[::1]:11434")
        self.assertEqual(credential_binding.normalize_destination("http://localhost:11434/v1/", personal=True, strip_v1=True),
                         "http://localhost:11434")
        self.assertEqual(credential_binding.personal_discovery_route("HTTP://LOCALHOST:11434/v1/"),
                         credential_binding.personal_discovery_route("http://localhost:11434"))
        for bad in ("", "ftp://localhost:11434", "http://user:pass@localhost:11434",
                    "http://localhost:11434?x=1", "http://localhost:11434#frag",
                    "https://api.openai.com/v1?key=1", "http://example.com"):
            with self.subTest(url=bad):
                self.assertIsNone(credential_binding.normalize_destination(bad, personal=True))

    def test_every_keyed_builtin_mode_has_a_route_and_non_keyed_modes_do_not(self):
        for mode, spec in SPECS.items():
            with self.subTest(mode=mode):
                route = credential_binding.provider_route(mode)
                if credential_binding.uses_key(mode):
                    self.assertIsNotNone(route)
                    self.assertEqual(route["kind"], "provider")
                    self.assertEqual(route["mode"], mode)
                    self.assertTrue(route["destination"].startswith("https://"))
                    self.assertIn("auth_method", route)
                else:
                    self.assertIsNone(route)

    def test_sharing_requires_same_destination_and_auth_method(self):
        self.assertTrue(credential_binding.routes_compatible_for_sharing("gemini_api", "gemini_images_api"))
        self.assertTrue(credential_binding.routes_compatible_for_sharing("gemini_images_api", "gemini_api"))
        self.assertFalse(credential_binding.routes_compatible_for_sharing("codex_api", "claude_api"))
        self.assertFalse(credential_binding.routes_compatible_for_sharing("grok_api", "minimax_api"))
        self.assertFalse(credential_binding.routes_compatible_for_sharing("deepseek_api", "qwen_api"))
        self.assertFalse(credential_binding.routes_compatible_for_sharing("gemini_api", "openai_images_api"))


class IssuerMismatchTests(unittest.TestCase):
    def test_recognizable_issuer_mismatches_rejected_before_any_request(self):
        transport_calls = []

        def forbid_transport(request):
            transport_calls.append(request.full_url)
            raise AssertionError("Outbound request must never fire on issuer mismatch")

        wrong_pairs = [
            ("grok_api", "sk-ant-api03-secret12345"),
            ("minimax_api", "sk-ant-api03-secret12345"),
            ("kimi_api", "sk-proj-openai12345"),
            ("deepseek_api", "sk-ant-api03-secret12345"),
            ("deepseek_api", "sk-proj-openai12345"),
            ("qwen_api", "xai-grokkey12345"),
            ("qwen_api", "AIzaSyGoogleKey1234567890"),
            ("gemini_api", "xai-grokkey12345"),
            ("openai_images_api", "AIzaSyGoogleKey1234567890"),
            ("gemini_images_api", "sk-ant-api03-secret12345"),
            ("tripo_api", "msy_meshykey12345"),
            ("meshy_api", "tsk_tripokey12345"),
            ("fal_api", "sk-proj-openai12345"),
            ("seedream_api", "sk-kimi-codekey12345"),
            ("grok_api", "sk-cp-minimaxplan12345"),
            ("grok_api", "sk-api-minimaxapi12345"),
            ("grok_api", "agk_" + "k" * 43),
            ("claude_api", "sk-proj-openai12345"),
            ("codex_api", "sk-ant-api03-secret12345"),
        ]
        for mode, bad_key in wrong_pairs:
            with self.subTest(mode=mode, prefix=bad_key[:10]):
                with self.assertRaises(ValueError):
                    credential_binding.clean_key(bad_key, mode=mode)
                if mode in HTTP_MODES:
                    with self.assertRaises(ValueError):
                        api_connections.probe_request(mode, bad_key)
                    checker = api_connections.ApiConnections(transport=forbid_transport)
                    checker.start({"id": "c1", "mode": mode}, bad_key)   # Refused as its result, no request.
                    checker.pump()
                    self.assertEqual(checker.results["c1"].state, "failed")
                    self.assertNotIn(bad_key, checker.results["c1"].message)
                    checker.close()
        self.assertEqual(transport_calls, [])

        # Outbound runtime launch, auth, generation, discovery, and endpoint checks reject before any I/O.
        with self.assertRaises(ValueError):
            runtime_launch.child_environment("claude_api", "sk-proj-wrong-issuer")
        with self.assertRaises(ValueError):
            runtime_launch.child_environment("grok_api", "sk-ant-wrong-issuer")
        with self.assertRaises(ValueError):
            generative.bind_generation({"id": "g1", "mode": "openai_images_api"}, "AIzaSyWrongIssuer1234567890",
                                       SimpleNamespace(state="verified", models=[{"id": "m"}], verified=True))
        with self.assertRaises(ValueError):
            generative.gemini_text_binding({"id": "g2", "mode": "gemini_images_api"}, "sk-ant-wrong-issuer")
        with self.assertRaises(ValueError):
            studio_generation.enhance_gemini("sk-ant-wrong-issuer", "gemini-4-carbon", "hi", "IMAGE", "m",
                                             transport=forbid_transport)
        with tempfile.TemporaryDirectory() as tmp:
            auth = authentication.NativeAuthentication()
            with self.assertRaises(ValueError):
                auth.start("codex_api", {}, tmp, login=True, api_key="sk-ant-wrong-issuer")

        opener = RecordingOpener()
        status, _reason = endpoint_discovery.models("http://localhost:11434", "sk-ant-wrong-issuer", opener=opener)
        self.assertEqual(status, "failed")
        self.assertEqual(opener.requests, [])

        org_ep = _org_endpoint()
        with self.assertRaises(ValueError):
            endpoint_check.run(org_ep, "sk-ant-wrong-issuer", opener=opener)
        self.assertEqual(opener.requests, [])

        # An org endpoint pointing directly to Anthropic's official host admits an Anthropic key.
        anthropic_ep = _org_endpoint(baseUrl="https://api.anthropic.com")
        self.assertEqual(credential_binding.clean_key("sk-ant-valid-org-key", endpoint=anthropic_ep),
                         "sk-ant-valid-org-key")
        # Generic / proxy keys are not falsely rejected.
        self.assertEqual(credential_binding.clean_key("proxy-virtual-key-1234", endpoint=org_ep),
                         "proxy-virtual-key-1234")
        self.assertEqual(credential_binding.clean_key("sk-ant-valid-claude-key", mode="claude_api"),
                         "sk-ant-valid-claude-key")
        self.assertEqual(credential_binding.clean_key("AIzaSyValidGoogleKey012345", mode="gemini_api"),
                         "AIzaSyValidGoogleKey012345")


class FixturePersonalServerPresetAndAddressChangeTests(unittest.TestCase):
    """Required fixture 1: personal server preset/address change makes ZERO requests to the new address with the old key."""

    def setUp(self):
        modules, _ = notices_fakes.build()
        self.mod_patch = patch.dict(sys.modules, modules)
        self.mod_patch.start()
        self.addCleanup(self.mod_patch.stop)
        for name in ("personal_endpoint_sheet", "endpoint_sheet"):
            sys.modules.pop("angelo_agent." + name, None)
            self.addCleanup(sys.modules.pop, "angelo_agent." + name, None)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(personal_endpoint_ui.close)
        personal_endpoint_ui.close()
        self.vault = FakeVault()
        self.fake_ui = SimpleNamespace(
            connection_directory=lambda: self.temp.name,
            _memory_keys={}, _controllers={},
            connection_in_use=lambda _id: False,
            replace_connection_key=lambda rec, key: self.fake_ui._memory_keys.__setitem__(rec["id"], key),
        )
        self.opener = RecordingOpener({
            "http://localhost:11434": ["qwen3:8b", "llama3.2"],
            "http://localhost:1234": ["lm-model"],
            "http://localhost:8000": ["vllm-model"],
        })
        p_ui = patch.object(personal_endpoint_ui, "_ui", lambda: self.fake_ui)
        p_vault = patch.object(personal_endpoint_ui, "_vault", lambda: self.vault)
        p_allow = patch.object(personal_endpoint_ui, "_policy_allows", lambda: True)
        p_disc_opener = patch.object(endpoint_discovery, "_opener", lambda: self.opener)
        p_chk_opener = patch.object(endpoint_check, "_opener", lambda personal=False: self.opener)
        for p in (p_ui, p_vault, p_allow, p_disc_opener, p_chk_opener):
            p.start()
            self.addCleanup(p.stop)
        self.sheet_mod = importlib.import_module("angelo_agent.personal_endpoint_sheet")

    def _finish_discovery(self, sheet, host):
        _wait_until(lambda: (personal_endpoint_ui.pump(),
                             (personal_endpoint_ui.discovery(sheet.token) or (None,))[0] != "running")[1])
        sheet._wait_for_models(host)

    def test_preset_change_clears_key_and_models_with_zero_requests_to_new_address_using_old_key(self):
        old_key = "personal-ollama-secret-0001"
        sheet = self.sheet_mod.PersonalEndpointSheet()
        host = FakeHost()

        # 1. Select Ollama preset, enter key, discover models.
        sheet.act("preset", "http://localhost:11434", host)
        field.paste(sheet.key, old_key)
        self.assertEqual(sheet._key_route, credential_binding.personal_discovery_route("http://localhost:11434"))
        sheet.act("find", None, host)
        self._finish_discovery(sheet, host)
        self.assertEqual(sheet.found, ["qwen3:8b", "llama3.2"])
        self.assertEqual(sheet.chosen, ["qwen3:8b"])
        self.assertEqual(len(self.opener.requests), 1)
        self.assertEqual(self.opener.requests[0][0], "http://localhost:11434/v1/models")
        self.assertEqual(self.opener.requests[0][1].get("authorization"), "Bearer " + old_key)

        # Clicking the SAME preset or switching runtime keeps key & discovered models.
        sheet.act("preset", "http://localhost:11434", host)
        sheet.act("runtime", "anthropic-messages", host)
        self.assertEqual(sheet.key.text, old_key)
        self.assertEqual(sheet.found, ["qwen3:8b", "llama3.2"])

        # 2. Switch to LM Studio preset -> key, binding, discovered models, and token clear immediately.
        sheet.act("preset", "http://localhost:1234", host)
        self.assertEqual(sheet.key.text, "")
        self.assertIsNone(sheet._key_route)
        self.assertEqual(sheet.found, [])
        self.assertEqual(sheet.chosen, [])
        self.assertEqual(sheet.token, "")

        # 3. Search LM Studio -> zero requests to 1234 carry old_key.
        sheet.act("find", None, host)
        self._finish_discovery(sheet, host)
        lm_requests = [r for r in self.opener.requests if "localhost:1234" in r[0]]
        self.assertEqual(len(lm_requests), 1)
        self.assertNotIn("authorization", lm_requests[0][1])
        self.assertFalse(any(old_key in str(h) for url, h in self.opener.requests if "localhost:1234" in url))

    def test_address_edit_clears_key_and_stale_bound_route_is_refused_with_zero_requests(self):
        old_key = "personal-ollama-secret-0002"
        sheet = self.sheet_mod.PersonalEndpointSheet()
        host = FakeHost()

        sheet.act("preset", "http://localhost:11434", host)
        field.paste(sheet.key, old_key)
        old_route = sheet._key_route
        sheet.act("find", None, host)
        self._finish_discovery(sheet, host)
        self.assertEqual(sheet.found, ["qwen3:8b", "llama3.2"])

        # Direct address edit (typing / paste) clears key + discovered models immediately.
        sheet.address.text = "http://localhost:8000"
        self.assertEqual(sheet.key.text, "")
        self.assertIsNone(sheet._key_route)
        self.assertEqual(sheet.found, [])
        self.assertEqual(sheet.chosen, [])

        # Even if a caller directly supplies the stale bound_route to Find or Add for the new address,
        # binding enforcement rejects BEFORE any HTTP request or file write.
        before = len(self.opener.requests)
        personal_endpoint_ui.start_discovery("stale-tok", "http://localhost:8000", old_key, bound_route=old_route)
        self.assertEqual(personal_endpoint_ui.discovery("stale-tok")[0], "failed")
        with self.assertRaises(ValueError):
            personal_endpoint_ui.add("vLLM", "http://localhost:8000", "openai-responses", ["vllm-model"],
                                     old_key, bound_route=old_route)
        self.assertEqual(len(self.opener.requests), before)
        self.assertFalse(any("localhost:8000" in url for url, _ in self.opener.requests))


class FixtureUpgradeWithMisboundLegacyRecordTests(unittest.TestCase):
    """Required fixture 2: upgrade with misbound legacy records makes ZERO outbound requests and requires re-entry."""

    def test_builtin_upgrade_with_misbound_and_unrouted_legacy_records_makes_zero_outbound_requests(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.addCleanup(saved_keys_ui.close)
            requests = []
            fake_ui = FakeUI(Path(tmp) / "accounts")
            fake_ui._api_connections = api_connections.ApiConnections(
                transport=lambda req: (requests.append(req.full_url), {"data": []})[1])
            grok = fake_ui.store.add("XAI", "API_KEY", "Grok")
            minimax = fake_ui.store.add("MINIMAX", "API_KEY", "MiniMax")
            kimi = fake_ui.store.add("KIMI", "API_KEY", "Kimi")
            gemini = fake_ui.store.add("GOOGLE", "API_KEY", "Gemini", group=GENAI)
            profile = profile_id(fake_ui.store.directory)
            backend = FakeBackend()
            # 1. Legacy bare key with wrong issuer prefix (Anthropic key under Grok).
            backend.items[account_name(grok["id"], profile)] = "sk-ant-legacy-misbound-0001"
            # 2. Legacy bare key on a record that stores an address of its own: its route cannot be established
            #    (a bare key with no such field binds to the mode's one official destination:
            #    test_native_legacy_key_upgrade.py).
            fake_ui.store.records[minimax["id"]]["base_url"] = "https://proxy.example.test/v1"
            backend.items[account_name(minimax["id"], profile)] = "legacy-opaque-key-no-route-0002"
            # 3. Route-enveloped key bound to a DIFFERENT provider (Claude route under Kimi).
            backend.items[account_name(kimi["id"], profile)] = json.dumps({
                "route": credential_binding.provider_route("claude_api"),
                "key": "sk-ant-from-claude-0003",
            })
            # 4. Route-enveloped key matching Gemini's route, but holding an xAI issuer key.
            backend.items[account_name(gemini["id"], profile)] = json.dumps({
                "route": credential_binding.provider_route("gemini_images_api"),
                "key": "xai-wrong-issuer-in-envelope-0004",
            })

            with patch.object(api_connections, "policy_refusal", lambda: None):
                saved_keys_ui.start(fake_ui, background=False, platform="darwin", backend=backend)
                settle_saved_keys(fake_ui)
                fake_ui._api_connections.pump()

            # Zero outbound requests, zero keys accepted into memory, all require re-entry.
            self.assertEqual(requests, [])
            self.assertEqual(fake_ui._memory_keys, {})
            self.assertEqual(fake_ui.replaced, [])
            for rec in (grok, minimax, kimi, gemini):
                with self.subTest(mode=rec["mode"]):
                    self.assertIn("re-enter", str(saved_keys_ui.missing_key_status(rec["id"])))
                    self.assertFalse(saved_keys_ui.can_load(rec, False))

            # Re-entering a valid key persists its route envelope and restores cleanly on restart.
            valid_key = "xai-fresh-valid-key-0005"
            saved_keys_ui.remember(grok, valid_key)
            settle_saved_keys(fake_ui)
            stored_blob = backend.items[account_name(grok["id"], profile)]
            self.assertEqual(credential_binding.unpack_stored(stored_blob),
                             (credential_binding.provider_route("grok_api"), valid_key))
            saved_keys_ui.close()

            restarted = FakeUI(fake_ui.store.directory)
            restarted.store.records[minimax["id"]]["base_url"] = "https://proxy.example.test/v1"   # As above.
            saved_keys_ui.start(restarted, background=False, platform="darwin", backend=backend)
            settle_saved_keys(restarted)
            self.assertEqual(restarted._memory_keys, {grok["id"]: valid_key})
            self.assertEqual(restarted.checks, [(grok["id"], valid_key)])

    def test_personal_and_org_endpoint_legacy_misbound_records_make_zero_requests(self):
        opener = RecordingOpener()
        # Personal endpoint legacy / misbound restore.
        with tempfile.TemporaryDirectory() as tmp:
            self.addCleanup(personal_endpoint_ui.close)
            personal_endpoint_ui.close()
            vault = FakeVault()
            fake_ui = SimpleNamespace(
                connection_directory=lambda: tmp, _memory_keys={}, _controllers={},
                connection_in_use=lambda _id: False,
                replace_connection_key=lambda rec, key: fake_ui._memory_keys.__setitem__(rec["id"], key),
            )
            entry = personal_endpoints.describe("Ollama", "http://localhost:11434", "openai-responses", ["m"], True)
            ep_id = personal_endpoints.add(tmp, entry)
            with patch.object(personal_endpoint_ui, "_ui", lambda: fake_ui), \
                    patch.object(personal_endpoint_ui, "_vault", lambda: vault), \
                    patch.object(personal_endpoint_ui, "_policy_allows", lambda: True), \
                    patch.object(endpoint_check, "_opener", lambda personal=False: opener):
                personal_endpoint_ui.refresh(fake_ui, force=True)
                ep = endpoint_connections.find_personal(ep_id)
                slot = endpoint_connections.personal_key_identity(ep_id)
                legacy_blobs = [
                    "legacy-bare-personal-key",
                    json.dumps({"origin": ep.origin, "key": "legacy-origin-only-key"}),
                    json.dumps({"route": dict(endpoint_routes.route(ep), origin="http://localhost:9999"), "key": "moved-key"}),
                    json.dumps({"route": endpoint_routes.route(ep), "key": "sk-ant-wrong-issuer-personal"}),
                ]
                for blob in legacy_blobs:
                    self.assertTrue(personal_endpoint_ui.key_loaded(fake_ui, slot, "load", "loaded", blob))
                    self.assertFalse(personal_endpoint_ui.has_key(ep_id))
                    self.assertEqual(fake_ui._memory_keys, {})
            self.assertEqual(opener.requests, [])

        # Organization endpoint legacy / misbound restore.
        self.addCleanup(endpoint_ui.close)
        endpoint_ui.close()
        vault = FakeVault()
        ep = _org_endpoint()
        fake_ui = SimpleNamespace(
            _memory_keys={}, _controllers={}, connection_in_use=lambda _id: False,
            replace_connection_key=lambda rec, key: fake_ui._memory_keys.__setitem__(rec["id"], key),
        )
        with patch.object(endpoint_ui, "_ui", lambda: fake_ui), \
                patch.object(endpoint_ui, "_vault", lambda: vault), \
                patch.object(endpoint_check, "_opener", lambda personal=False: opener):
            endpoint_ui.refresh(fake_ui, _org_view(ep), CONSOLE, managed_policy.Policy(), now=100.0)
            slot = endpoint_ui.key_slot(HEX)
            legacy_blobs = [
                "legacy-bare-org-key",
                json.dumps({"origin": ep.origin, "key": "legacy-origin-only-org"}),
                json.dumps({"route": dict(endpoint_routes.route(ep), origin="https://other.example.test:443"), "key": "moved"}),
                json.dumps({"route": endpoint_routes.route(ep), "key": "sk-ant-wrong-issuer-org"}),
            ]
            for blob in legacy_blobs:
                self.assertTrue(endpoint_ui.key_loaded(fake_ui, slot, "load", "loaded", blob))
                self.assertFalse(endpoint_ui.has_key(HEX))
                self.assertEqual(fake_ui._memory_keys, {})
        self.assertEqual(opener.requests, [])


    def test_pre_binding_full_route_records_load_only_along_their_own_route_with_zero_requests(self):
        """Upgrade: a 2.2 saved endpoint key kept its full route (origin, URLs, auth header, routing headers) in the
        unnormalized shape. That route is established, so the key loads along it (no re-entry, no probe); the same
        record no longer matches once the address or credential kind changed."""
        opener = RecordingOpener()
        with tempfile.TemporaryDirectory() as tmp:
            self.addCleanup(personal_endpoint_ui.close)
            personal_endpoint_ui.close()
            vault = FakeVault()
            fake_ui = SimpleNamespace(
                connection_directory=lambda: tmp, _memory_keys={}, _controllers={},
                connection_in_use=lambda _id: False,
                replace_connection_key=lambda rec, key: fake_ui._memory_keys.__setitem__(rec["id"], key),
            )
            entry = personal_endpoints.describe("Ollama", "http://localhost:11434", "openai-responses", ["m"], True)
            ep_id = personal_endpoints.add(tmp, entry)
            with patch.object(personal_endpoint_ui, "_ui", lambda: fake_ui), \
                    patch.object(personal_endpoint_ui, "_vault", lambda: vault), \
                    patch.object(personal_endpoint_ui, "_policy_allows", lambda: True), \
                    patch.object(endpoint_check, "_opener", lambda personal=False: opener):
                personal_endpoint_ui.refresh(fake_ui, force=True)
                ep = endpoint_connections.find_personal(ep_id)
                slot = endpoint_connections.personal_key_identity(ep_id)
                old = endpoint_routes.pre_binding_route(ep)
                self.assertNotIn("credential", old)
                moved = dict(old, origin="http://localhost:9999")
                self.assertTrue(personal_endpoint_ui.key_loaded(
                    fake_ui, slot, "load", "loaded", json.dumps({"route": moved, "key": "moved-22-key"})))
                self.assertFalse(personal_endpoint_ui.has_key(ep_id))
                self.assertTrue(personal_endpoint_ui.key_loaded(
                    fake_ui, slot, "load", "loaded", json.dumps({"route": old, "key": "kept-22-personal-key"})))
                self.assertTrue(personal_endpoint_ui.has_key(ep_id))
            self.assertEqual(opener.requests, [])

        self.addCleanup(endpoint_ui.close)
        endpoint_ui.close()
        ep = _org_endpoint()
        old = endpoint_routes.pre_binding_route(ep)
        self.assertIsNone(endpoint_routes.change(old, ep))
        self.assertIsNotNone(endpoint_routes.change(dict(old, origin="https://other.example.test:443"), ep))
        # The same 2.2 route no longer binds a member key once the server takes none.
        self.assertIsNotNone(endpoint_routes.change(old, _org_endpoint(credential="none")))
        fake_ui = SimpleNamespace(
            _memory_keys={}, _controllers={}, connection_in_use=lambda _id: False,
            replace_connection_key=lambda rec, key: fake_ui._memory_keys.__setitem__(rec["id"], key),
        )
        with patch.object(endpoint_ui, "_ui", lambda: fake_ui), \
                patch.object(endpoint_ui, "_vault", lambda: FakeVault()), \
                patch.object(endpoint_check, "_opener", lambda personal=False: opener):
            endpoint_ui.refresh(fake_ui, _org_view(ep), CONSOLE, managed_policy.Policy(), now=100.0)
            self.assertTrue(endpoint_ui.key_loaded(fake_ui, endpoint_ui.key_slot(HEX), "load", "loaded",
                                                   json.dumps({"route": old, "key": "kept-22-org-key"})))
            self.assertTrue(endpoint_ui.has_key(HEX))
        self.assertEqual(opener.requests, [])


class MountPathTests(unittest.TestCase):
    def test_find_models_binds_and_requests_from_the_same_root_for_a_v1_mount(self):
        """A server mounted at /v1 serves its API at /v1/v1: the form binds the key to the root with one /v1
        stripped, and Find models compares and requests from that same root (never strips a second time)."""
        address = "http://localhost:8080/v1/v1"
        bound = credential_binding.personal_discovery_route(address)
        self.assertEqual(bound["destination"], "http://localhost:8080/v1")
        calls = []
        token = "mount-path-0007"
        self.addCleanup(personal_endpoint_ui.forget_discovery, token)
        with patch.object(endpoint_discovery, "models", lambda root, key: calls.append((root, key)) or ("done", ["m"])):
            personal_endpoint_ui.start_discovery(token, address, "mount-key-0007", bound_route=bound)
            host_waits.until(lambda: calls, what="personal endpoint discovery")
        self.assertNotEqual(personal_endpoint_ui.discovery(token)[0], "failed", personal_endpoint_ui.discovery(token))
        self.assertEqual(calls, [("http://localhost:8080/v1", "mount-key-0007")])


class EveryFormAndRestorePathTableTests(unittest.TestCase):
    """Required fixture 3: declarative table enumerating EVERY credential form and restore/enforcement path."""

    def setUp(self):
        import angelo_agent
        before = dict(sys.modules)
        before_attrs = dict(angelo_agent.__dict__)
        modules, _ = notices_fakes.build()
        self.mod_patch = patch.dict(sys.modules, modules)
        self.mod_patch.start()
        def _restore_imported():
            self.mod_patch.stop()
            for name in list(sys.modules):
                if name.startswith("angelo_agent.") and name not in before:
                    sys.modules.pop(name, None)
            for name, mod in before.items():
                if name.startswith("angelo_agent.") and sys.modules.get(name) is not mod:
                    sys.modules[name] = mod
            for key in list(angelo_agent.__dict__):
                if key not in before_attrs:
                    delattr(angelo_agent, key)
            for key, val in before_attrs.items():
                if angelo_agent.__dict__.get(key) is not val:
                    setattr(angelo_agent, key, val)
        self.addCleanup(_restore_imported)
        for name in ("providers_sheet", "personal_endpoint_sheet", "endpoint_sheet"):
            sys.modules.pop("angelo_agent." + name, None)
        self.addCleanup(connection_form.clear_memory_routes)
        self.addCleanup(saved_keys_ui.close)
        self.addCleanup(personal_endpoint_ui.close)
        self.addCleanup(endpoint_ui.close)

    # -- individual path verifiers referenced by PATH_TABLE -------------------------------------------------
    def _verify_providers_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = connections.ConnectionStore(tmp)
            calls = []
            fake_ui = SimpleNamespace(
                connections=lambda: store, methods=provider_registry.methods, spec_for=provider_registry.spec_for,
                clean_key=api_connections.clean_key, shown=str,
                connection_status=lambda _r: "Checking", connection_ready=lambda _r: False,
                _api_connections=SimpleNamespace(running=set()),
                _authentication=SimpleNamespace(running=set(), status={}),
            )
            import angelo_agent
            stubs = {
                "angelo_agent.ui": fake_ui,
                "angelo_agent.saved_keys_ui": SimpleNamespace(is_remembered=lambda _i: True, available=lambda: True,
                                                              TEXT=saved_keys_ui.TEXT),
                "angelo_agent.connection_access": SimpleNamespace(personal_refusal_now=lambda: None),
            }
            with patch.dict(sys.modules, stubs), \
                    patch.multiple(angelo_agent, create=True, **{k.split(".")[1]: v for k, v in stubs.items()}):
                mod = importlib.import_module("angelo_agent.providers_sheet")
                mod.bpy.ops.angelo.new_connection = lambda *a, **k: (calls.append((a, k)), {'FINISHED'})[1]
                sheet = mod.ConnectionSheet(group=CODING, provider="XAI", method="API_KEY")
                host = FakeHost()
                field.paste(sheet.key, "xai-bound-key-0001")
                self.assertEqual(sheet._key_route, credential_binding.provider_route("grok_api"))
                # Destination changes clear key + binding.
                sheet.act("provider", "MINIMAX", host)
                self.assertEqual((sheet.key.text, sheet._key_route), ("", None))
                field.paste(sheet.key, "test-minimax-key")
                sheet.act("group", GENAI, host)
                self.assertEqual((sheet.key.text, sheet._key_route), ("", None))
                sheet.act("group", CODING, host)
                sheet.act("provider", "ANTHROPIC", host)
                sheet.act("method", "API_KEY", host)
                field.paste(sheet.key, "sk-ant-bound-0002")
                sheet.act("method", "SUBSCRIPTION", host)
                self.assertEqual((sheet.key.text, sheet._key_route), ("", None))
                # Wrong-issuer rejected before operator call.
                sheet.act("method", "API_KEY", host)
                sheet.act("provider", "XAI", host)
                field.paste(sheet.key, "sk-ant-wrong-issuer")
                sheet.submit(host)
                self.assertEqual(sheet.status[0], "error")
                self.assertEqual(calls, [])

    def _verify_new_connection_operator(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = connections.ConnectionStore(tmp)
            replaced, checks = [], []
            op_cls = _extract_ui_class("ANGELO_OT_new_connection", {
                "GROUPS": provider_registry.GROUPS, "CODING": CODING,
                "new_connection_providers": None, "connections": lambda: store,
                "methods": provider_registry.methods, "spec_for": provider_registry.spec_for,
                "MODE_BY_CONNECTION": provider_registry.MODE_BY_CONNECTION, "uses_key": provider_registry.uses_key,
                "HTTP_MODES": HTTP_MODES, "is_coding": provider_registry.is_coding,
                "runtime_kind": provider_registry.runtime_kind, "preferences": lambda: None,
                "preferences_ui": SimpleNamespace(redraw=lambda: None),
                "_authentication": SimpleNamespace(status={}, start=lambda *a, **k: None),
                "connection_settings": lambda *a, **k: {}, "state_directory": lambda: tmp,
                "saved_keys_ui": saved_keys_ui,
                "shared_keys_ui": SimpleNamespace(key_source_items=None, chosen_source=lambda *_a: None,
                                                  initial_choice=lambda _r: "NEW"),
                "report_refusal": lambda _op: None,
                "connection_in_use": lambda _id: False,
                "replace_connection_key": lambda r, k: replaced.append((r["mode"], k)),
                "remember_saved_key": lambda *a: None,
                "_memory_keys": {}, "_api_connections": SimpleNamespace(start=lambda r, k: checks.append((r["mode"], k))),
            })
            reports = []
            op = SimpleNamespace(
                connection_id="", group=CODING, provider="XAI", method="API_KEY",
                connection_name="Grok", api_key="", key_source="NEW", remember_key=True,
                model="", runtime_path="", reuse_existing=False, extended_context_1m=False,
                report=lambda lvl, msg: reports.append((lvl, msg)),
            )
            # Bind key at entry for XAI, then change provider -> key & binding cleared immediately.
            op.api_key = "xai-valid-0001"
            connection_form.new_connection_api_key_changed(op, None)
            connection_form.new_connection_provider_changed(op, None)
            self.assertEqual(op.api_key, "")
            # Bind key for XAI, then silently mutate provider without callback -> execute rejects binding drift.
            op.provider = "XAI"
            op.api_key = "generic-valid-key"
            connection_form.new_connection_api_key_changed(op, None)
            op.provider = "MINIMAX"
            self.assertEqual(op_cls.execute(op, None), {'CANCELLED'})
            # Wrong issuer rejected before save.
            op.api_key = "sk-ant-wrong-issuer"
            connection_form.new_connection_api_key_changed(op, None)
            self.assertEqual(op_cls.execute(op, None), {'CANCELLED'})
            self.assertEqual((store.records, replaced, checks), ({}, [], []))

    def _verify_legacy_api_key_operator(self):
        memory_keys = {}
        prefs = SimpleNamespace(provider="claude_api")
        reports = []
        op_cls = _extract_ui_class("ANGELO_OT_api_key", {
            "preferences": lambda: prefs, "report_refusal": lambda _op: None,
            "get_controller": lambda: SimpleNamespace(busy=False, invalidate_runtime=lambda: None),
            "_memory_keys": memory_keys, "prepare_controller": lambda: None,
            "preferences_ui": SimpleNamespace(redraw=lambda: None),
            "runtime_bindings": SimpleNamespace(end_mode_key=lambda _m: None),
        })
        op = SimpleNamespace(mode="", key="", report=lambda lvl, msg: reports.append((lvl, msg)))
        # Open for claude_api, enter key, prefs.provider changes in background -> execute refuses retargeting.
        connection_form.api_key_bind_target(op, prefs)
        op.key = "sk-ant-bound-to-claude"
        connection_form.api_key_changed(op, None)
        prefs.provider = "codex_api"
        self.assertEqual(op_cls.execute(op, None), {'CANCELLED'})
        self.assertEqual(memory_keys, {})
        # Wrong issuer for codex_api rejected.
        op.mode = "codex_api"
        op.key = "sk-ant-wrong-for-codex"
        connection_form.api_key_changed(op, None)
        self.assertEqual(op_cls.execute(op, None), {'CANCELLED'})
        self.assertEqual(memory_keys, {})

    def _verify_personal_sheet_add(self):
        sheet_mod = importlib.import_module("angelo_agent.personal_endpoint_sheet")
        sheet = sheet_mod.PersonalEndpointSheet()
        host = FakeHost()
        opener = RecordingOpener()
        with patch.object(endpoint_discovery, "_opener", lambda: opener):
            sheet.act("preset", "http://localhost:11434", host)
            field.paste(sheet.key, "sk-ant-wrong-issuer")
            sheet.act("find", None, host)
            self.assertEqual(sheet.status[0], "error")
            self.assertEqual(opener.requests, [])
            sheet.act("preset", "http://localhost:1234", host)
            self.assertEqual((sheet.key.text, sheet._key_route, sheet.found), ("", None, []))

    def _verify_personal_sheet_manage(self):
        with tempfile.TemporaryDirectory() as tmp:
            personal_endpoint_ui.close()
            vault, opener = FakeVault(), RecordingOpener()
            fake_ui = SimpleNamespace(
                connection_directory=lambda: tmp, _memory_keys={}, _controllers={},
                connection_in_use=lambda _id: False,
                replace_connection_key=lambda rec, key: fake_ui._memory_keys.__setitem__(rec["id"], key),
            )
            entry = personal_endpoints.describe("Ollama", "http://localhost:11434", "openai-responses", ["m"], True)
            ep_id = personal_endpoints.add(tmp, entry)
            with patch.object(personal_endpoint_ui, "_ui", lambda: fake_ui), \
                    patch.object(personal_endpoint_ui, "_vault", lambda: vault), \
                    patch.object(personal_endpoint_ui, "_policy_allows", lambda: True), \
                    patch.object(endpoint_check, "_opener", lambda personal=False: opener):
                personal_endpoint_ui.refresh(fake_ui, force=True)
                sheet_mod = importlib.import_module("angelo_agent.personal_endpoint_sheet")
                sheet = sheet_mod.PersonalEndpointSheet(ep_id)
                field.paste(sheet.key, "sk-ant-wrong-issuer")
                self.assertFalse(sheet.submit())
                self.assertFalse(personal_endpoint_ui.has_key(ep_id))
                # Enter valid key, then endpoint moves on disk -> submit & test both refuse.
                field.paste(sheet.key, "local-valid-key-0001")
                personal_endpoints.remove(tmp, ep_id)
                moved = dict(entry, baseUrl="http://localhost:1234")
                personal_endpoints.add(tmp, moved)
                personal_endpoint_ui.refresh(fake_ui, force=True)
                self.assertFalse(sheet.submit())
                self.assertFalse(personal_endpoint_ui.has_key(ep_id))
                host = FakeHost()
                sheet._test(host)
                self.assertEqual(sheet.status[0], "error")
                self.assertEqual(opener.requests, [])

    def _verify_org_endpoint_sheet(self):
        endpoint_ui.close()
        vault, opener = FakeVault(), RecordingOpener()
        ep1 = _org_endpoint(baseUrl="https://one.example.test")
        ep2 = _org_endpoint(baseUrl="https://two.example.test")
        fake_ui = SimpleNamespace(
            _memory_keys={}, _controllers={}, connection_in_use=lambda _id: False,
            replace_connection_key=lambda rec, key: fake_ui._memory_keys.__setitem__(rec["id"], key),
        )
        with patch.object(endpoint_ui, "_ui", lambda: fake_ui), \
                patch.object(endpoint_ui, "_vault", lambda: vault), \
                patch.object(endpoint_check, "_opener", lambda personal=False: opener):
            endpoint_ui.refresh(fake_ui, _org_view(ep1), CONSOLE, managed_policy.Policy(), now=100.0)
            sheet_mod = importlib.import_module("angelo_agent.endpoint_sheet")
            sheet = sheet_mod.EndpointSheet(HEX)
            # Wrong issuer rejected before set_key.
            field.paste(sheet.key, "sk-ant-wrong-org-issuer")
            self.assertFalse(sheet.submit())
            self.assertFalse(endpoint_ui.has_key(HEX))
            # Enter valid key for ep1, then admin moves endpoint to ep2 before Save -> submit refuses!
            field.paste(sheet.key, "org-valid-key-0001")
            endpoint_ui.refresh(fake_ui, _org_view(ep2), CONSOLE, managed_policy.Policy(), now=101.0)
            self.assertFalse(sheet.submit())
            self.assertFalse(endpoint_ui.has_key(HEX))
            host = FakeHost()
            sheet._test(host)
            self.assertEqual(sheet.status[0], "error")
            self.assertEqual(opener.requests, [])

    def _verify_saved_keys_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_ui = FakeUI(Path(tmp) / "accounts")
            grok = fake_ui.store.add("XAI", "API_KEY", "Grok")
            backend = FakeBackend()
            fal = fake_ui.store.add("FAL", "API_KEY", "fal", group=GENAI)   # Two hosts: no single destination.
            profile = profile_id(fake_ui.store.directory)
            opaque = fake_ui.store.add("XAI", "API_KEY", "Grok 2")
            backend.items[account_name(grok["id"], profile)] = "xai-legacy-raw-key"
            backend.items[account_name(opaque["id"], profile)] = "legacy-raw-key"
            backend.items[account_name(fal["id"], profile)] = "legacy-raw-fal-key"
            saved_keys_ui.start(fake_ui, background=False, platform="darwin", backend=backend)
            settle_saved_keys(fake_ui)
            # Only a bare key with its own issuer's prefix binds to Grok's one official destination: upgraded in
            # place, checked once the routed value is saved. An opaque key and fal's are entered again.
            self.assertEqual(fake_ui._memory_keys, {grok["id"]: "xai-legacy-raw-key"})
            self.assertEqual(credential_binding.unpack_stored(backend.items[account_name(grok["id"], profile)]),
                             (credential_binding.provider_route("grok_api"), "xai-legacy-raw-key"))
            self.assertEqual(fake_ui.checks, [(grok["id"], "xai-legacy-raw-key")])

    def _verify_shared_keys_restore_and_mirror(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = connections.ConnectionStore(tmp)
            images = store.add("GOOGLE", "API_KEY", "Gemini Images", group=GENAI)
            coding = store.add("GOOGLE", "API_KEY", "Gemini Coding", group=CODING)
            grok = store.add("XAI", "API_KEY", "Grok", group=CODING)
            shared_keys.link(store.records, coding, images["id"])
            with self.assertRaises(ValueError):
                shared_keys.link(store.records, grok, images["id"])
            checks = []
            fake_ui = SimpleNamespace(
                connections=lambda: store, _memory_keys={images["id"]: "sk-ant-wrong-issuer"},
                _controllers={}, HTTP_MODES=HTTP_MODES,
                catalogs=lambda: SimpleNamespace(invalidate=lambda _i: None),
                _api_connections=SimpleNamespace(invalidate=lambda _i: None,
                                                 start=lambda r, k: checks.append((r["id"], k))),
                runtime_bindings=SimpleNamespace(retire_connection=lambda _i: None),
            )
            with patch.object(shared_keys_ui, "_ui", lambda: fake_ui):
                shared_keys_ui.share(images["id"])
            self.assertNotIn(coding["id"], fake_ui._memory_keys)
            self.assertEqual(checks, [])

    def _verify_personal_endpoint_restore_and_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            personal_endpoint_ui.close()
            vault = FakeVault()
            fake_ui = SimpleNamespace(
                connection_directory=lambda: tmp, _memory_keys={}, _controllers={},
                connection_in_use=lambda _id: False,
                replace_connection_key=lambda rec, key: fake_ui._memory_keys.__setitem__(rec["id"], key),
            )
            entry = personal_endpoints.describe("Ollama", "http://localhost:11434", "openai-responses", ["m"], True)
            ep_id = personal_endpoints.add(tmp, entry)
            with patch.object(personal_endpoint_ui, "_ui", lambda: fake_ui), \
                    patch.object(personal_endpoint_ui, "_vault", lambda: vault), \
                    patch.object(personal_endpoint_ui, "_policy_allows", lambda: True):
                personal_endpoint_ui.refresh(fake_ui, force=True)
                personal_endpoint_ui.set_key(ep_id, "personal-valid-key-0001")
                self.assertTrue(personal_endpoint_ui.has_key(ep_id))
                # Editing the endpoint's URL on disk drops the bound key immediately on refresh.
                personal_endpoints.remove(tmp, ep_id)
                personal_endpoints.add(tmp, dict(entry, baseUrl="http://localhost:1234"))
                personal_endpoint_ui.refresh(fake_ui, force=True)
                self.assertFalse(personal_endpoint_ui.has_key(ep_id))
                self.assertEqual(fake_ui._memory_keys, {})

    def _verify_org_endpoint_restore_and_command_route(self):
        endpoint_ui.close()
        vault = FakeVault()
        ep1 = _org_endpoint(source="policy", baseUrl="https://one.example.test", credential="command",
                            command=["/bin/echo", "k"])
        ep2 = _org_endpoint(source="policy", baseUrl="https://two.example.test", credential="command",
                            command=["/bin/echo", "k"])
        pol1 = managed_policy.Policy(custom_endpoints=(ep1,), organization="org-1")   # The view's org: they run.
        pol2 = managed_policy.Policy(custom_endpoints=(ep2,), organization="org-1")
        fake_ui = SimpleNamespace(
            _memory_keys={}, _controllers={}, connection_in_use=lambda _id: False,
            replace_connection_key=lambda rec, key: fake_ui._memory_keys.__setitem__(rec["id"], key),
        )
        with patch.object(endpoint_ui, "_ui", lambda: fake_ui), \
                patch.object(endpoint_ui, "_vault", lambda: vault), \
                patch.object(endpoint_keys, "run_command", lambda _ep: True):
            endpoint_ui.refresh(fake_ui, _org_view(ep1), CONSOLE, pol1, now=100.0)
            # A successful key-program result is installed for ep1 first.
            endpoint_keys._finished.append((HEX, "sso-short-lived-key", "", 600))
            endpoint_ui._apply_sourced(fake_ui)
            self.assertTrue(endpoint_ui.has_key(HEX))
            # A move drops the key in memory. (A key program's token finishing across a move is the documented
            # renewal-route limit, ai_providers.rst.)
            endpoint_ui.refresh(fake_ui, _org_view(ep2), CONSOLE, pol2, now=101.0)
            self.assertFalse(endpoint_ui.has_key(HEX))
            self.assertEqual(fake_ui._memory_keys, {})
            # Credential change (member_key -> none) drops the member's key.
            ep_member = _org_endpoint(baseUrl="https://one.example.test", credential="member_key")
            ep_none = _org_endpoint(baseUrl="https://one.example.test", credential="none")
            endpoint_ui.refresh(fake_ui, _org_view(ep_member), CONSOLE, managed_policy.Policy(), now=102.0)
            endpoint_ui.set_key(HEX, "org-member-key-0001")
            self.assertTrue(endpoint_ui.has_key(HEX))
            endpoint_ui.refresh(fake_ui, _org_view(ep_none), CONSOLE, managed_policy.Policy(), now=103.0)
            self.assertFalse(endpoint_ui.has_key(HEX))
            self.assertEqual(fake_ui._memory_keys, {})

    def _verify_outbound_check_binding(self):
        connection_form.set_memory_route("c-bound", "grok_api")
        # Record mutated to another mode -> bound_memory_key refuses before ApiConnections.start.
        with self.assertRaises(ValueError):
            connection_form.bound_memory_key({"id": "c-bound", "mode": "minimax_api"}, {"c-bound": "generic-key"})
        # Credential="none" endpoint with non-empty key refused before HTTP request.
        opener = RecordingOpener()
        ep_none = _org_endpoint(credential="none")
        with self.assertRaises(ValueError):
            endpoint_check.run(ep_none, "stray-key", opener=opener)
        self.assertEqual(opener.requests, [])

    PATH_TABLE = (
        ("form:providers_sheet.ConnectionSheet", "_verify_providers_sheet"),
        ("form:ui.ANGELO_OT_new_connection+connection_form", "_verify_new_connection_operator"),
        ("form:ui.ANGELO_OT_api_key+connection_form", "_verify_legacy_api_key_operator"),
        ("form:personal_endpoint_sheet.PersonalEndpointSheet(add)", "_verify_personal_sheet_add"),
        ("form:personal_endpoint_sheet.PersonalEndpointSheet(manage)", "_verify_personal_sheet_manage"),
        ("form:endpoint_sheet.EndpointSheet", "_verify_org_endpoint_sheet"),
        ("restore:saved_keys_ui", "_verify_saved_keys_restore"),
        ("restore:shared_keys+shared_keys_ui", "_verify_shared_keys_restore_and_mirror"),
        ("restore:personal_endpoint_ui", "_verify_personal_endpoint_restore_and_reload"),
        ("restore:endpoint_ui+endpoint_keys", "_verify_org_endpoint_restore_and_command_route"),
        ("enforce:outbound_checks_and_sinks", "_verify_outbound_check_binding"),
    )

    def test_every_enumerated_form_and_restore_path_enforces_the_binding_invariant(self):
        for label, method_name in self.PATH_TABLE:
            with self.subTest(path=label):
                getattr(self, method_name)()

    def test_every_secret_entry_field_in_addon_uses_watched_field_or_update_hook(self):
        """A source inventory of today's secret-field spellings, so a new credential form is noticed: it reads the
        literal source, and the per-form behaviour (capture and clearing of the binding) is asserted by the table."""
        addon_dir = ADDON / "angelo_agent"
        secret_fields = []
        for path in sorted(addon_dir.glob("*.py")):
            if path.name in ("ui_kit_field.py", "card_gallery.py"):
                continue
            text = path.read_text(encoding="utf-8")
            if "secret=True" in text:
                secret_fields.append(path.name)
                self.assertIn("WatchedField(secret=True", text, f"{path.name} must bind secret entry with WatchedField")
                self.assertNotIn("FieldState(secret=True", text, f"{path.name} must not use unbound FieldState(secret=True)")
        self.assertEqual(secret_fields, ["endpoint_sheet.py", "personal_endpoint_sheet.py", "providers_sheet.py"])
        ui_source = UI_PATH.read_text(encoding="utf-8")
        self.assertIn("update=connection_form.new_connection_api_key_changed", ui_source)
        self.assertIn("update=connection_form.new_connection_group_changed", ui_source)
        self.assertIn("update=connection_form.new_connection_provider_changed", ui_source)
        self.assertIn("update=connection_form.new_connection_method_changed", ui_source)
        self.assertIn("update=connection_form.new_connection_key_source_changed", ui_source)
        self.assertIn("update=connection_form.api_key_changed", ui_source)
        self.assertIn("update=connection_form.api_key_mode_changed", ui_source)


if __name__ == "__main__":
    unittest.main()
