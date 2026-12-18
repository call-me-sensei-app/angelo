# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A new chat starts on the model the chat it replaces uses (``new_chat_model.inherited_model``).

A person selected a non-default model, but each new chat fell back to the catalog default and required the selection
again. Only an explicit choice is carried, and only when the new chat lands on the same connection and that connection
still offers the model; a chat on its connection's default leaves the next one there.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import new_chat_model  # noqa: E402
from angelo_agent.new_chat_model import inherited_model  # noqa: E402

MODELS = [{"id": "default-model", "default": True}, {"id": "chosen-model", "default": False}]


class InheritedModelTests(unittest.TestCase):
    def test_the_chosen_model_carries_into_the_new_chat(self):
        self.assertEqual(inherited_model("chosen-model", "c1", "c1", MODELS), "chosen-model")

    def test_a_chat_on_its_connections_default_leaves_the_next_on_that_default(self):
        self.assertEqual(inherited_model("", "c1", "c1", MODELS), "")

    def test_another_connection_never_takes_this_chats_model(self):
        self.assertEqual(inherited_model("chosen-model", "c1", "c2", MODELS), "")

    def test_a_model_the_connection_no_longer_offers_is_not_carried(self):
        self.assertEqual(inherited_model("gone-model", "c1", "c1", MODELS), "")

    def test_no_connection_and_no_offer_carry_nothing(self):
        self.assertEqual(inherited_model("chosen-model", None, None, MODELS), "")
        self.assertEqual(inherited_model("chosen-model", "c1", "c1", []), "")

    def test_the_offer_may_be_ids_or_entries(self):
        self.assertEqual(inherited_model("chosen-model", "c1", "c1", ["chosen-model"]),
                         "chosen-model")


class RememberedTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = temporary.name

    def test_a_choice_is_remembered_per_connection(self):
        new_chat_model.remember(self.directory, "c1", "chosen-model")
        self.assertEqual(new_chat_model.remembered(self.directory, "c1"), "chosen-model")
        self.assertEqual(new_chat_model.remembered(self.directory, "c2"), "")

    def test_choosing_default_clears_it(self):
        new_chat_model.remember(self.directory, "c1", "chosen-model")
        new_chat_model.remember(self.directory, "c1", "")
        self.assertEqual(new_chat_model.remembered(self.directory, "c1"), "")

    def test_for_chat_prefers_its_live_choice_and_checks_the_current_offer(self):
        current = SimpleNamespace(state={"options": {"model": "chosen-model"}},
                                  selection_connection_id="c1", selection_models=MODELS, models=MODELS)
        new_chat_model.remember(self.directory, "c1", "default-model")
        self.assertEqual(new_chat_model.for_chat(self.directory, current, "c1", MODELS), "chosen-model")
        self.assertEqual(new_chat_model.for_chat(self.directory, current, "c1", [MODELS[0]]), "default-model")
        self.assertEqual(new_chat_model.for_chat(self.directory, current, "c2", MODELS), "")

    def test_explicit_empty_catalog_does_not_reuse_a_stale_model_offer(self):
        current = SimpleNamespace(state={"options": {"model": "chosen-model"}},
                                  selection_connection_id="c1", selection_models=MODELS, models=MODELS)
        new_chat_model.remember(self.directory, "c1", "chosen-model")
        self.assertEqual(new_chat_model.for_chat(self.directory, current, "c1", []), "")

    def test_different_connection_never_reuses_currents_model_catalog_when_offered_is_none(self):
        current = SimpleNamespace(state={"options": {"model": "chosen-model"}},
                                  selection_connection_id="c1", selection_models=MODELS, models=MODELS)
        new_chat_model.remember(self.directory, "c2", "chosen-model")
        self.assertEqual(new_chat_model.for_chat(self.directory, current, "c2", None), "")
        self.assertEqual(new_chat_model.for_chat(self.directory, current, "c2", MODELS), "chosen-model")

    def test_an_unreadable_memory_is_no_choice(self):
        path = new_chat_model.memory_path(self.directory)
        path.write_text("not json", encoding="utf-8")
        self.assertEqual(new_chat_model.remembered(self.directory, "c1"), "")


class WiringTests(unittest.TestCase):
    def body(self, name):
        return (Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent" / name).read_text(
            encoding="utf-8")

    def test_a_new_chat_sets_the_inherited_model_before_its_first_save(self):
        source = self.body("ui.py")
        start = source.index("def create_session(")
        body = source[start:source.index("\ndef ", start + 10)]
        self.assertIn("new_chat_model.apply_new_chat(", body)
        self.assertLess(body.index("new_chat_model.apply_new_chat("), body.index("controller.save()"))

    def test_the_persons_own_choice_is_remembered_for_the_next_chat(self):
        source = self.body("ui.py")
        self.assertIn('new_chat_model.remember(state_directory(), connection_id, model or "")', source)

    def test_the_external_conversation_inherits_before_its_first_save(self):
        source = self.body("external_host.py")
        start = source.index("    def create_conversation(")
        body = source[start:source.index("\n    def ", start + 10)]
        self.assertIn("new_chat_model.inherit_external(directory, state)", body)
        self.assertLess(body.index("new_chat_model.inherit_external("), body.index(".save(state)"))


if __name__ == "__main__":
    unittest.main()
