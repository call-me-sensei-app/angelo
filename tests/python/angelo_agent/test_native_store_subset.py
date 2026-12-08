# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""store_subset: a billed run's store holds only the connections it uses, each profile left where it is."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import store_subset
from angelo_agent import storage

CLAUDE, CODEX, KEY = ("6f1c2a5e-0d4b-4c35-9a3e-2b8f1e7d9c01", "5c8809ec-1111-4222-8333-944455556666",
                      "0b0e8f3a-7777-4888-9999-aaaabbbbcccc")
ELSEWHERE = "9a9a9a9a-1234-4321-8765-0f0f0f0f0f0f"


class SubsetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="store-subset-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.source = self.root / "bench"
        self.source.mkdir()
        self.own_profile = str(self.root / "kept" / "claude-profile" / ELSEWHERE)
        self.stored = {"version": 3, "connections": [
            {"id": CLAUDE, "mode": "claude_subscription", "label": "Claude"},
            {"id": CODEX, "mode": "codex_subscription", "label": "Codex"},
            {"id": KEY, "mode": "anthropic_api", "label": "Key"},
            {"id": ELSEWHERE, "mode": "claude_subscription", "native_profile": self.own_profile}]}
        (self.source / "connections.json").write_text(json.dumps(self.stored), encoding="utf-8")
        (self.source / "connections.json.kept").write_text(json.dumps(self.stored), encoding="utf-8")

    def made(self, *identities):
        store = store_subset.subset(self.source, identities, self.root / "run" / "connections")
        return store, json.loads((store / "connections.json").read_text(encoding="utf-8"))

    def test_only_the_named_connections_are_kept_with_their_profiles_where_they_are(self):
        store, written = self.made(CLAUDE.upper(), KEY)
        self.assertEqual([record["id"] for record in written["connections"]], [CLAUDE, KEY])
        self.assertEqual(written["version"], 3)
        claude = written["connections"][0]
        self.assertEqual(claude["native_profile"], str(self.source.absolute() / "claude-profile" / CLAUDE))
        # The app accepts the folder as a saved native profile (as its own import_metadata records one).
        self.assertEqual(storage.valid_profile_directory(claude["native_profile"], CLAUDE, claude["mode"]),
                         claude["native_profile"])
        self.assertNotIn("native_profile", written["connections"][1])   # An API key has no CLI profile.
        # No read-back copies; the profile kept outside is retained as an import leaves it (C's private folders).
        self.assertEqual(sorted(path.name for path in store.iterdir()), ["connections.json", store_subset.RETAINED])
        from angelo_agent import private_roots
        self.assertEqual(store_subset.RETAINED, private_roots.RETAINED_PROFILES)
        self.assertEqual(private_roots.retained_profiles(store), [claude["native_profile"]])

    def test_a_profile_the_record_already_names_is_kept(self):
        _store, written = self.made(ELSEWHERE)
        self.assertEqual(written["connections"][0]["native_profile"], self.own_profile)

    def test_a_connection_the_store_lacks_or_a_bad_id_is_refused_and_nothing_is_written(self):
        for identities in ([CLAUDE, "8e8e8e8e-0000-4000-8000-000000000000"], ["not-an-id"]):
            with self.assertRaises(ValueError):
                store_subset.subset(self.source, identities, self.root / "refused")
            self.assertFalse((self.root / "refused").exists())

    def test_the_folder_is_new(self):
        self.made(CLAUDE)
        with self.assertRaises(FileExistsError):
            self.made(CLAUDE)


if __name__ == "__main__":
    unittest.main()
