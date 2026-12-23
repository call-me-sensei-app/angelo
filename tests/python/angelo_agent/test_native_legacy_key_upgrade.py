# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Upgrade of pre-2.3 bare saved keys of built-in connections (credential_binding.legacy_route / restore_saved).

A 2.2 form kept a typed key across any provider change, so a bare saved key is taken only with positive evidence: a
recognized prefix of its mode's own provider, on a mode with one official destination and a record with no address of
its own. Such a key loads, its links get their copy (the ordinary mirror, unchecked), and it is kept again as
``{route, key}``; the migration sends nothing. Once that rewrite is saved, the key and its current links are checked
as any restored key is, in the same launch, without applying the key again or retiring a runtime. A failed or
timed-out rewrite keeps the key for the session, unchecked. Everything else is entered again and never sent.
Fake keys and a recording transport only: nothing here reaches a network.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core"
sys.path[:0] = [str(ADDON), str(HERE)]

import host_waits  # noqa: E402
from angelo_agent import api_connections, credential_binding, saved_keys_ui, shared_keys, shared_keys_ui  # noqa: E402
from angelo_agent.connections import ConnectionStore  # noqa: E402
from angelo_agent.provider_registry import HTTP_MODES, MODE_BY_CONNECTION, SPECS  # noqa: E402
from angelo_agent.saved_keys import account_name, profile_id  # noqa: E402
from test_native_api_providers import mode_transport  # noqa: E402
from test_native_saved_keys import FakeBackend  # noqa: E402

CONNECTION_OF = {mode: key for key, mode in MODE_BY_CONNECTION.items()}
SAVED_MODES = sorted(mode for mode in SPECS if mode in CONNECTION_OF
                     and saved_keys_ui.uses_saved_key({"mode": mode, "id": "x"}))
# Pinned by hand, independently of the code under test: a new keyed mode must be judged here.
EVIDENCE = {"claude_api": "sk-ant-", "gemini_api": "AIza", "gemini_images_api": "AIza", "grok_api": "xai-",
            "kimi_code_plan": "sk-kimi-", "meshy_api": "msy_", "minimax_api": "sk-api-", "minimax_plan": "sk-cp-",
            "openai_images_api": "sk-proj-", "tripo_api": "tsk_"}   # Its own provider's recognized prefix.
NO_EVIDENCE = ["deepseek_api", "fal_api", "higgsfield_api", "kimi_api", "kling_api", "magnific_api", "model_studio_api",
               "qwen_api", "scenario_api", "seedream_api"]   # No such prefix (fal has 3 hosts; model_studio is workspace-scoped).


BALANCES = {"tripo_api": {"code": 0, "data": {"balance": 42.25}}, "meshy_api": {"balance": 10}}


def provider(mode):
    """A successful provider answer for ``mode`` (a credit balance for 3D, both Gemini catalogs on Google's host)."""
    if mode in BALANCES:
        return lambda request: BALANCES[mode]
    if SPECS[mode]["provider"] == "GOOGLE":
        names = [m["id"] for gemini in ("gemini_api", "gemini_images_api") for m in SPECS[gemini]["models"]]
        return lambda request: {"models": [{"name": "models/" + name} for name in names]}
    return mode_transport(mode)


def owned_key(mode):
    return EVIDENCE[mode] + "legacy-fixture-key-never-sent-0001"


def origin(url):
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


class LinkUI:
    """What saved_keys_ui and shared_keys_ui use from ui.py; keys are given to links through the real share()."""
    HTTP_MODES = HTTP_MODES

    def __init__(self, directory, transport):
        self.store = ConnectionStore(directory)
        self._memory_keys, self._controllers, self.retired = {}, {}, []
        self._api_connections = api_connections.ApiConnections(transport=transport)
        self.runtime_bindings = SimpleNamespace(retire_connection=self.retired.append)

    def connection_directory(self):
        return str(self.store.directory)

    def connections(self):
        return self.store

    def catalogs(self):
        return SimpleNamespace(invalidate=lambda _identity: None)

    def replace_connection_key(self, record, secret, check=True):   # As ui.replace_connection_key does.
        self._memory_keys[record["id"]] = api_connections.clean_key(secret, record["mode"])
        self._api_connections.invalidate(record["id"])
        self.retired.append(record["id"])
        shared_keys_ui.share(record["id"], check=check)


class Harness(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.round = 0
        self.addCleanup(saved_keys_ui.close)
        for target, name, value in ((api_connections, "policy_refusal", lambda: None),
                                    (shared_keys_ui, "_ui", lambda: self.ui)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def start(self, answer):
        """A fresh store and checker; ``answer(request)`` is the provider. Requests are recorded with the key sent
        and whether that key's own saved value was already routed when it went out."""
        saved_keys_ui.close()
        self.round += 1
        self.backend, self.sent, self.slots = FakeBackend(), [], {}

        def transport(request):
            for _name, value in request.header_items():
                slot = self.slots.get(value.split()[-1])
                if slot is not None:
                    routed = credential_binding.unpack_stored(self.backend.items.get(slot))[0] is not None
                    self.sent.append((request.full_url, value.split()[-1], routed))
            return answer(request)
        self.ui = LinkUI(self.directory / ("accounts-%d" % self.round), transport)
        self.addCleanup(self.ui._api_connections.close)

    def add(self, mode, value=None):
        group, provider, method = CONNECTION_OF[mode]
        extra = {"workspace_id": "llm-legacy001", "region": "ap-southeast-1"} if SPECS[mode].get("workspace_host") else {}
        record = self.ui.store.add(provider, method, mode, group=group, **extra)
        if value is not None:
            slot = account_name(record["id"], profile_id(self.ui.store.directory))
            self.backend.items[slot] = value
            self.slots[value] = slot
        return record["id"]

    def record(self, identity):
        return self.ui.store.records[identity]

    def load(self):
        saved_keys_ui.start(self.ui, background=False, platform="darwin", backend=self.backend)

        def pump():
            saved_keys_ui.pump(self.ui)
            self.ui._api_connections.pump()

        host_waits.until(
            lambda: not saved_keys_ui._vault._pending and not self.ui._api_connections.running,
            pump=pump,
            what="migration or its checks",
        )

    def ready(self, identity):   # ui.connection_ready for an HTTP mode.
        result = self.ui._api_connections.results.get(identity)
        return bool(self.ui._memory_keys.get(identity) and result and result.state == "verified" and result.models)

    def refused(self, identity):
        self.assertNotIn(identity, self.ui._memory_keys)
        self.assertEqual(saved_keys_ui._vault.state[identity], ("load", "rejected"))


class InventoryTests(unittest.TestCase):
    def test_the_pinned_inventory_covers_every_saved_key_mode(self):
        self.assertEqual(sorted(list(EVIDENCE) + NO_EVIDENCE), SAVED_MODES)
        for mode in EVIDENCE:
            self.assertIsNotNone(credential_binding.legacy_route({"mode": mode}), mode)
        self.assertIsNone(credential_binding.legacy_route({"mode": "fal_api"}))
        self.assertIsNone(credential_binding.legacy_route({"mode": "model_studio_api"}))


class MigrationTests(Harness):
    def test_a_bare_key_with_its_own_issuer_upgrades_and_is_usable_this_launch(self):
        for mode in EVIDENCE:
            with self.subTest(mode=mode):
                self.start(provider(mode))
                identity = self.add(mode, owned_key(mode))
                self.load()
                self.assertEqual(self.ui._memory_keys.get(identity), owned_key(mode))
                slot = self.slots[owned_key(mode)]
                self.assertEqual(credential_binding.unpack_stored(self.backend.items[slot]),
                                 (credential_binding.provider_route(mode), owned_key(mode)))
                self.assertTrue(all(routed for _url, _key, routed in self.sent), "a request before the rewrite")
                if mode in HTTP_MODES:
                    self.assertTrue(self.ready(identity), self.ui._api_connections.results.get(identity))
                    self.assertEqual({origin(url) for url, _k, _r in self.sent}, {origin(SPECS[mode]["base_url"])})
                else:
                    self.assertEqual(self.sent, [])

    def test_a_linked_connection_gets_its_copy_once_and_is_checked_after_the_rewrite(self):
        self.start(provider("gemini_api"))
        source = self.add("gemini_images_api", owned_key("gemini_images_api"))
        linked = self.add("gemini_api")
        shared_keys.link(self.ui.store.records, self.record(linked), source)
        controller = SimpleNamespace(state={"connection_id": linked}, provider=None, invalidated=[])
        controller.invalidate_runtime = controller.invalidated.append
        self.ui._controllers["chat"] = controller
        self.load()
        self.assertEqual(self.ui._memory_keys.get(linked), owned_key("gemini_images_api"))
        self.assertTrue(self.ready(linked), self.ui._api_connections.results.get(linked))
        self.assertTrue(self.sent and all(routed for _url, _key, routed in self.sent), "a request before the rewrite")
        self.assertEqual(self.ui.retired.count(linked), 1, "the key is given to the link once, at migration")
        self.assertEqual(controller.invalidated.count(linked), 1)

    def test_an_opaque_or_foreign_bare_key_is_entered_again_and_never_sent(self):
        self.start(lambda request: {"data": []})
        keys = {mode: "legacy-opaque-key-0002-" + mode for mode in SAVED_MODES}
        keys.update(grok_api="agk_" + "k" * 43, minimax_api="sk-ant-api03-legacy", tripo_api="sk-proj-legacy-0003")
        ids = {mode: self.add(mode, key) for mode, key in keys.items()}
        self.load()
        for mode, identity in ids.items():
            with self.subTest(mode=mode):
                self.refused(identity)
        self.assertEqual(self.sent, [])

    def test_a_record_carrying_its_own_address_is_entered_again(self):
        self.start(lambda request: {"data": []})
        fields = ("base_url", "proxy")
        ids = [self.add("grok_api", owned_key("grok_api") + field) for field in fields]
        for identity, field in zip(ids, fields):   # Set once every record is added (add re-reads the store).
            self.record(identity)[field] = "https://relay.example.test/v1"
        self.load()
        for identity in ids:
            self.refused(identity)
        self.assertEqual(self.sent, [])


class RewriteOutcomeTests(Harness):
    """The checks follow a rewrite that persisted; a failed or timed-out one leaves the key for this session only."""

    def migrate(self, kind, outcome, before_release=None):
        self.start(provider("gemini_api"))
        source = self.add("gemini_images_api", owned_key("gemini_images_api"))
        linked = self.add("gemini_api")
        shared_keys.link(self.ui.store.records, self.record(linked), source)
        with patch.object(saved_keys_ui, "remember", lambda record, secret: None):   # The rewrite never queues.
            saved_keys_ui.start(self.ui, background=False, platform="darwin", backend=self.backend)
            host_waits.until(
                lambda: source in self.ui._memory_keys,
                pump=lambda: saved_keys_ui.pump(self.ui),
                what="legacy key load",
            )
        self.assertEqual(self.ui._memory_keys.get(linked), owned_key("gemini_images_api"))
        self.assertEqual(self.sent, [])
        if before_release is not None:
            before_release(source, linked)
        vault_pump = saved_keys_ui._vault.pump
        with patch.object(saved_keys_ui._vault, "pump", lambda: [(source, kind, outcome, None)] + vault_pump()):
            saved_keys_ui.pump(self.ui)
            self.states.append(self.watch())

        def pump_checks():
            if self.ui._api_connections.running:
                self.ui._api_connections.pump()
                self.states.append(self.watch())

        host_waits.until(
            lambda: not self.ui._api_connections.running,
            pump=pump_checks,
            what="connection checks after rewrite",
        )
        return source, linked

    def setUp(self):
        super().setUp()
        self.states, self.watch = [], lambda: None

    def test_a_link_verified_while_the_rewrite_is_pending_keeps_its_result(self):
        """Refresh status verifies the linked coding connection while the rewrite is pending; the save completing
        neither re-checks it nor flips it to checking, so a new chat still finds it ready (ui.connection_ready)."""
        kept = {}

        def refresh_status(source, linked):   # ANGELO_OT_connection_check on the link, as a person runs it.
            checker = self.ui._api_connections
            checker.start(self.record(linked), self.ui._memory_keys[linked])
            host_waits.until(lambda: linked not in checker.running, pump=checker.pump, what="linked connection check")
            self.assertTrue(self.ready(linked))
            kept["result"], kept["sent"] = checker.results[linked], len(self.sent)
            self.watch = lambda: (self.ready(linked), checker.results.get(linked) is kept["result"])
        source, linked = self.migrate("save", "saved", refresh_status)
        self.assertTrue(self.states)
        self.assertTrue(all(ready and same for ready, same in self.states), self.states)
        self.assertTrue(self.ready(source), "the source still needed its check")
        self.assertEqual(len(self.sent), kept["sent"] + 1, "only the source is checked after the save")

    def test_a_saved_rewrite_checks_the_key_and_its_links(self):
        for outcome in ("saved", "saved_needs_approval"):
            with self.subTest(outcome=outcome):
                source, linked = self.migrate("save", outcome)
                self.assertTrue(self.ready(source) and self.ready(linked))

    def test_a_failed_or_timed_out_rewrite_keeps_the_key_unchecked_for_this_session(self):
        for outcome in ("timeout", "denied", "unavailable"):
            with self.subTest(outcome=outcome):
                source, linked = self.migrate("save", outcome)
                self.assertEqual(self.sent, [])
                self.assertIn(source, self.ui._memory_keys)
                self.assertIsNone(self.ui._api_connections.results.get(linked))

    def test_remember_turned_off_while_pending_checks_the_links(self):
        source, linked = self.migrate("forget", "forgotten")
        self.assertTrue(self.ready(linked))
        self.assertIsNone(self.ui._api_connections.results.get(source), "the Remember edit checks the source itself")


class RestoreSavedTests(unittest.TestCase):
    def test_restore_saved_needs_positive_evidence(self):
        for mode in EVIDENCE:
            self.assertEqual(credential_binding.restore_saved(owned_key(mode), {"mode": mode}), (owned_key(mode), True))
            with self.assertRaises(ValueError):   # "re-enter", or the mode's own key-format reason first.
                credential_binding.restore_saved("legacy-opaque-key-0004", {"mode": mode})
        for raw in ("", "   ", "{not json", '{"key": "x"}', '{"route": {}, "key": "x"}', None, 7):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                credential_binding.restore_saved(raw, {"mode": "grok_api"})
        with self.assertRaises(ValueError):
            credential_binding.restore_saved(owned_key("grok_api"), {"mode": "no_such_mode"})


if __name__ == "__main__":
    unittest.main()
