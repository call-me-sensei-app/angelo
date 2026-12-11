# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2.4.0 context-folder continuity, MCP visibility, external folder imports, and game-dev suffixes. No Blender here."""

import suite_isolation  # noqa: F401

from pathlib import Path
import sys
import tempfile
import types
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import attachment_file, context_folder as cf, context_folder_host as host  # noqa: E402
from angelo_agent import external_agent, external_clients, grant_authority as ga, grant_guard  # noqa: E402
import angelo_guard_twin  # noqa: E402
angelo_guard_twin.stand_in_for_the_person(globals())


class ContextFolderExternalTests(unittest.TestCase):
    def setUp(self):
        angelo_guard_twin.strict_for(self)
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.state = self.base / "state"
        self.state.mkdir()
        self.game_root = self.base / "my-game"
        self.game_root.mkdir()
        self.art_root = self.base / "art-refs"
        self.art_root.mkdir()

    def test_game_dev_text_suffixes_are_readable(self):
        for suffix in (".cpp", ".h", ".hpp", ".hlsl", ".wgsl", ".gdshader", ".unity", ".prefab",
                       ".mat", ".csproj", ".sln", ".rs", ".lua", ".luau", ".cmake", ".tsx", ".jsx"):
            self.assertIn(suffix, cf.TEXT_SUFFIXES, suffix)
        for blocked in (".exe", ".dll", ".dylib", ".so", ".blend", ".env", ".pem", ".key"):
            self.assertNotIn(blocked, cf.TEXT_SUFFIXES, blocked)

    def test_inherit_copies_grants_read_only_and_never_widens_write(self):
        grants = cf.Grants(self.state)
        first = grants.attach("chat-old", self.game_root)
        second = grants.attach("chat-old", self.art_root)
        self.assertIsNotNone(grants.writable("chat-old", first))
        self.assertIsNone(grants.writable("chat-old", second))

        # Inheriting copies both readable grants as read-only reference folders; never widens write.
        copied = grants.inherit("chat-old", "chat-new")
        self.assertEqual(copied, 2)
        records = grants.records("chat-new")
        self.assertEqual([r["path"].name for r in records], ["my-game", "art-refs"])
        for record in records:
            self.assertFalse(record["working"])
            self.assertIsNone(grants.writable("chat-new", record["id"]))
            self.assertIsNotNone(grants.readable("chat-new", record["id"]))

        # C holds read grants for chat-new, and NO working grant; legacy flag prevents silent working promotion.
        self.assertIsNone(ga.value(ga.CONTEXT_FOLDERS, "chat-new/working"))
        for record in records:
            self.assertEqual(ga.value(ga.CONTEXT_FOLDERS, f"chat-new/{record['id']}"),
                             cf.folder_digest(record["path"]))
            self.assertTrue(grants.state("chat-new", record["id"]).legacy)

    def test_inherit_is_refused_inside_agent_code(self):
        grants = cf.Grants(self.state)
        grants.attach("chat-old", self.game_root)
        with grant_guard.agent_script(), self.assertRaises(PermissionError):
            grants.inherit("chat-old", "chat-new")
        self.assertEqual(grants.records("chat-new"), [])

    def test_summary_is_path_free_and_surfaces_in_external_mcp_state(self):
        grants = host.grants(self.state)
        grants.attach("chat-ext", self.game_root)
        grants.attach("chat-ext", self.art_root)
        store = types.SimpleNamespace(directory=self.state, session_id="chat-ext")
        controller = types.SimpleNamespace(
            store=store,
            telemetry=types.SimpleNamespace(directory=self.state),
            state={"id": "chat-ext", "options": {"approval": "AUTO_BOUNDED", "mode": "AGENT"},
                   "messages": [], "title": "Claude Code"},
            external_client="claude-code",
            trusted_scripts=False,
            always_allow_scripts=False,
            busy=False,
            cancelled=False,
            turn_running=lambda: False,
            pending={},
            document="doc-1",
            document_invalid=False,
        )
        rows = host.summary(controller)
        self.assertEqual([r["folder"] for r in rows], ["my-game", "art-refs"])
        self.assertEqual([r["role"] for r in rows], ["working", "reference"])
        # Zero disk paths ever leave the host.
        serialized = str(rows)
        self.assertNotIn(str(self.base), serialized)
        self.assertNotIn(str(self.game_root), serialized)

        state = external_agent.conversation_state(controller)
        self.assertEqual(state["context_folders"], rows)

    def test_external_attachment_file_allows_folder_path_but_refuses_chat_reference(self):
        self.assertNotIn(attachment_file.TOOL, external_clients.NEVER_FOR_APPS)
        self.assertIn(attachment_file.TOOL, external_clients.DIRECT_TOOLS)
        controller = types.SimpleNamespace(external_client="claude-code", state={"id": "chat-ext", "messages": []})
        refusal = attachment_file._up_front(controller, str(uuid.uuid4()))
        self.assertIsNotNone(refusal)
        self.assertEqual(refusal["error"], attachment_file.EXTERNAL_REFERENCE_REFUSED)
        self.assertEqual(refusal["error_code"], "UNSUPPORTED")
        self.assertEqual(attachment_file.validate({"path": "textures/albedo.png", "folder": "my-game"}),
                         {"path": "textures/albedo.png", "folder": "my-game"})

    def test_host_inherit_emits_removable_folder_cards_and_refuses_agent_code(self):
        grants = host.grants(self.state)
        grants.attach("chat-old", self.game_root)
        emitted = []
        old_ctrl = types.SimpleNamespace(
            store=types.SimpleNamespace(directory=self.state),
            state={"id": "chat-old"},
        )
        new_ctrl = types.SimpleNamespace(
            store=types.SimpleNamespace(directory=self.state),
            state={"id": "chat-new-cards"},
            version=0,
            emit=lambda event, payload: emitted.append((event, payload)),
        )
        # host.inherit is behind grant_guard.entry: refused inside agent code.
        with grant_guard.agent_script(), self.assertRaises(PermissionError):
            host.inherit(old_ctrl, new_ctrl)
        self.assertEqual(emitted, [])

        count = host.inherit(old_ctrl, new_ctrl)
        self.assertEqual(count, 1)
        self.assertEqual(len(emitted), 1)
        event, payload = emitted[0]
        self.assertEqual(event, "message")
        self.assertTrue(payload.get("notice"))
        self.assertEqual(payload.get("context_folder"), "my-game")
        records = grants.records("chat-new-cards")
        self.assertEqual(payload.get("context_folder_id"), records[0]["id"])
        self.assertEqual(payload.get("i18n")[0], host.ATTACHED)
        # card_folder resolves the emitted card so Remove and Make working folder pills render.
        resolved = host.card_folder(new_ctrl, payload)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["id"], records[0]["id"])
        self.assertFalse(resolved["working"])


if __name__ == "__main__":
    unittest.main()
