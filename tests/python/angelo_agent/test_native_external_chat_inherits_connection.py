# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""New External chats inherit a ready connection/model without inheriting approval authority.

Exercise the actual creation/save path with a UI double, without Blender or provider accounts.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import angelo_agent  # noqa: E402
from angelo_agent.external_host import ExternalHost, EXTERNAL_PROVIDER  # noqa: E402
from angelo_agent.new_chat_model import remember  # noqa: E402
from angelo_agent.sessions import SessionCollection, SessionStore  # noqa: E402


class InheritanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = temporary.name
        sessions = SessionCollection(self.directory)
        environment = SimpleNamespace(state_directory=lambda: self.directory, sessions=lambda: sessions)
        self.host = ExternalHost(environment)
        self.host._apps = {"studio-client": {"app": "other", "approval": "READ_ONLY"}}
        self.record = {"id": "af7d572b-de79-4eb8-9ce9-bd091b8445fd", "mode": "codex_subscription"}
        self.shown = SimpleNamespace(state={"options": {"model": "model-a", "approval": "AUTO_BOUNDED"}},
                                     selection_connection_id="af7d572b-de79-4eb8-9ce9-bd091b8445fd", models=[{"id": "model-a"}],
                                     selection_models=[])

    def create(self, *, label="studio-client", shown=True, ready=True, record_error=None, catalog=None, coding=True):
        attrs = dict(get_controller=lambda: self.shown if shown else None,
                     connection_record=mock.Mock(return_value=self.record, side_effect=record_error),
                     connection_ready=lambda record: ready,
                     is_coding=lambda record: coding)
        if catalog is not None:
            attrs["catalogs"] = lambda: SimpleNamespace(entries=catalog)
        ui = SimpleNamespace(**attrs)
        with mock.patch.object(angelo_agent, "ui", ui, create=True):
            identity = self.host.create_conversation(label, approval="ASK")
        return SessionStore(self.directory, identity).load()

    def test_ready_connection_and_explicit_model_are_saved_without_loosening_approval(self):
        state = self.create()
        self.assertEqual(state["connection_id"], "af7d572b-de79-4eb8-9ce9-bd091b8445fd")
        self.assertEqual(state["provider"], "codex_subscription")
        self.assertEqual(state["model"], "model-a")
        self.assertEqual(state["options"]["model"], "model-a")
        self.assertEqual(state["options"]["approval"], "READ_ONLY")

    def test_inheritance_uses_the_shared_new_chat_model_policy(self):
        from angelo_agent import new_chat_model
        with mock.patch.object(new_chat_model, "for_chat", wraps=new_chat_model.for_chat) as policy:
            state = self.create()
        policy.assert_called_once_with(self.directory, self.shown, self.record["id"], None)
        self.assertEqual(state["options"]["model"], "model-a")

    def test_live_catalog_entries_are_used_when_available(self):
        self.shown.models = []
        state = self.create(catalog={self.record["id"]: [{"id": "model-a"}]})
        self.assertEqual(state["options"]["model"], "model-a")

    def test_selection_catalog_takes_precedence_over_previous_runtime_models(self):
        # A refreshed selection can remove a model while the old runtime still lists it.
        self.shown.selection_models = [{"id": "model-b"}]
        state = self.create()
        self.assertEqual(state["connection_id"], self.record["id"])
        self.assertNotEqual(state["options"].get("model"), "model-a")
        self.assertEqual(state["options"]["approval"], "READ_ONLY")

    def test_a_ready_connection_keeps_its_provider_mode(self):
        self.record["mode"] = "claude_subscription"
        state = self.create()
        self.assertEqual(state["provider"], "claude_subscription")
        self.assertEqual(state["connection_id"], self.record["id"])
        self.assertEqual(state["options"]["approval"], "READ_ONLY")

    def test_removed_model_is_not_inherited(self):
        self.shown.models = [{"id": "model-b"}]
        state = self.create()
        self.assertEqual(state["connection_id"], "af7d572b-de79-4eb8-9ce9-bd091b8445fd")
        self.assertNotEqual(state["options"].get("model"), "model-a")

    def test_another_connections_model_is_not_inherited(self):
        self.shown.selection_connection_id = "c032efcf-58d9-42e0-88f3-78332527e38a"
        state = self.create()
        self.assertNotEqual(state["options"].get("model"), "model-a")

    def test_remembered_model_is_a_fallback_only_when_still_offered(self):
        self.shown.state["options"]["model"] = ""
        remember(self.directory, "af7d572b-de79-4eb8-9ce9-bd091b8445fd", "model-a")
        self.assertEqual(self.create()["options"]["model"], "model-a")
        self.shown.models = [{"id": "model-b"}]
        self.assertNotEqual(self.create()["options"].get("model"), "model-a")

    def test_absent_unready_non_coding_or_keyless_cli_leaves_chat_unbound(self):
        for options in ({"shown": False}, {"ready": False}, {"coding": False},
                        {"record_error": RuntimeError("unavailable")}, {"label": "read-only-cli"}):
            with self.subTest(options=options):
                state = self.create(**options)
                self.assertFalse(state.get("connection_id"))
                self.assertEqual(state["provider"], EXTERNAL_PROVIDER)


if __name__ == "__main__":
    unittest.main()
