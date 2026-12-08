# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A paid media action sends only on the key its surface showed (2.2.0 final audit, Codex r2 MUST 4, the class).

Open Generate (or a Photo Drop card, or Markup's question) on a personal connection, replace and verify its key in
another window, then confirm: the surface resolved the binding and dropped it, and the submit resolved the same
connection again, billing the new key under the old approval. Each surface now keeps the binding's credential scope
when it shows its paid action (``studio_ops.binding_scope``), and ``studio_ops.start_job``, which every one of them
goes through, requires it and sends nothing when the binding it is about to use has another, as the agent's Studio
approval does (``studio_agent.precondition``). The real surfaces and ``start_job`` run here against
``blender_stand_in``; each case shows the action on one key, replaces it, and confirms.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock

from blender_stand_in import StandIn  # noqa: E402
import angelo_guard_twin  # noqa: E402

MODELS = {"IMAGE": {"connection": "conn", "name": "GPT Image", "mode": "openai_images_api", "id": "gpt-image-2.5-flare",
                    "account": "Production", "ready": True, "verified": True},
          "3D": {"connection": "conn", "name": "Meshy 7", "mode": "meshy_api", "id": "meshy-7", "account": "Production",
                 "ready": True, "verified": True},
          "VIDEO": {"connection": "conn", "name": "Seedance", "mode": "fal_api", "id": "fal-ai/seedance",
                    "account": "Production", "ready": True, "verified": True}}


class Keys:
    """The connection's key as AI Providers holds it now: ``replace()`` is another window's Replace key."""

    def __init__(self):
        self.scope, self.sent = "old-key", []

    def binding(self, connection):
        return SimpleNamespace(scope_digest=lambda scope=self.scope: scope)

    def replace(self):
        self.scope = "new-key"


class Surfaces(unittest.TestCase):
    def setUp(self):
        self.stand_in = StandIn(["studio", "studio_ops", "photo_drop_card", "photo_drop", "markup_edit_host"])
        self.stand_in.__enter__()
        from angelo_agent import studio_ops
        self.ops, self.keys = studio_ops, Keys()
        ui = types.ModuleType("angelo_agent.ui")
        ui.generation_binding = self.keys.binding
        self.patches = [mock.patch.dict(sys.modules, {"angelo_agent.ui": ui}),
                        mock.patch.object(studio_ops, "library",   # Reached only past the key check.
                                          mock.Mock(side_effect=AssertionError("sent on a replaced key")))]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.stand_in.__exit__(None, None, None)

    def refused(self, call):
        with self.assertRaises(ValueError) as raised:
            angelo_guard_twin.harness(call)
        self.assertIn("key changed after you opened Generate", str(raised.exception))

    def generate_dialog(self, kind):
        """Media Studio's Generate: invoke shows the dialog on the old key; the key is replaced; Generate confirms."""
        ops, model = self.ops, MODELS[kind]
        state = {"kind": kind, "prompt": "a cat", "aspect": "1:1", "resolution": "1K", "quality": "auto",
                 "background": "auto", "size": "auto", "polycount": 10000, "texture": True, "folder": "ALL",
                 "references": [], "notice": ""}
        op = ops.ANGELO_OT_studio_generate()
        op.area_pointer, op.reports = "0", []
        op.report = lambda kind_, text: op.reports.append(str(text))
        context = SimpleNamespace(window_manager=SimpleNamespace(invoke_props_dialog=lambda *a, **k: {'RUNNING_MODAL'}))
        from angelo_agent import studio_3d_price, studio_generation, studio_video_ui, fal_video, flow_prices
        with mock.patch.object(ops, "state_for", lambda pointer: state), \
                mock.patch.object(ops, "selected", lambda state_: model), \
                mock.patch.object(studio_generation, "validate_generation", lambda *a: None), \
                mock.patch.object(studio_3d_price, "estimate", lambda *a: None), \
                mock.patch.object(studio_3d_price, "price_line", lambda *a: ""), \
                mock.patch.object(studio_3d_price, "prompt_unused", lambda *a: False), \
                mock.patch.object(studio_video_ui, "options", lambda *a: {}), \
                mock.patch.object(studio_video_ui, "inputs", lambda state_: {"first": None, "last": None,
                                                                              "references": [], "videos": []}), \
                mock.patch.object(studio_video_ui, "price_options", lambda *a: {}), \
                mock.patch.object(studio_video_ui, "price_line", lambda *a: ""), \
                mock.patch.object(fal_video, "validate_any", lambda *a: None), \
                mock.patch.object(flow_prices, "estimate", lambda *a: None):
            self.assertEqual(angelo_guard_twin.harness(op.invoke, context, None), {'RUNNING_MODAL'})
            self.keys.replace()
            op._offered = (400, 300)   # Its dialog drew all it commits to (dialog_disclosure), so only the key differs.
            self.assertEqual(op.execute(context), {'CANCELLED'})
        self.assertTrue(any("key changed after you opened Generate" in r for r in op.reports), op.reports)

    def test_generate_image(self):
        self.generate_dialog("IMAGE")

    def test_generate_3d(self):
        self.generate_dialog("3D")

    def test_generate_video(self):
        self.generate_dialog("VIDEO")

    def test_photo_drop(self):
        """The card shows its model row on the old key; the key is replaced; Make a 3D model."""
        from angelo_agent import flow_prices, photo_drop, photo_drop_card, studio, studio_agent, studio_generation
        card = photo_drop_card.PhotoDropCard.__new__(photo_drop_card.PhotoDropCard)
        facts = SimpleNamespace(model=MODELS["3D"], models=[MODELS["3D"]])
        from angelo_agent import connection_access   # The drop hands the card its key lookup (scope_of).
        with mock.patch.object(photo_drop_card.kit.BaseCard, "__init__", lambda *a, **k: None, create=True):
            photo_drop_card.PhotoDropCard.__init__(card, facts, None, lambda action, card_: None, scope_of=lambda m:
                                                   connection_access.scope_of(m, self.keys.binding))
        self.assertEqual(card.scope, "old-key", "the card keeps the key its model row shows")
        self.keys.replace()
        drop = photo_drop.Drop.__new__(photo_drop.Drop)
        drop.path = "photo.png"
        drop._drop_view = lambda: None   # Its view still shows its scene (card_scene's own check, tested there).
        with mock.patch.object(studio, "library", lambda: None), \
                mock.patch.object(studio, "_references", SimpleNamespace(import_images=lambda *a: []), create=True), \
                mock.patch.object(studio_agent, "generation_options", lambda *a: {}), \
                mock.patch.object(studio_generation, "validate_generation", lambda *a: None), \
                mock.patch.object(flow_prices, "estimate", lambda *a: None):
            self.refused(lambda: drop.make_model(card.facts.model, card.scope))

    def test_markup_edit(self):
        """Markup's question shows the model on the old key; the key is replaced; the edit starts."""
        from angelo_agent import markup_edit_host as host, markup_tools
        state = SimpleNamespace(session=SimpleNamespace(doc=SimpleNamespace(size=(64, 64))), controller=None,
                                working="")
        said = []
        with mock.patch.object(markup_tools, "AI_EDITS", True), \
                mock.patch.object(host, "_models", lambda: [MODELS["IMAGE"]]), \
                mock.patch.object(host.me, "choose", lambda models, action, preferred: models[0]), \
                mock.patch.object(host.me, "card_lines", lambda *a: []):
            host.card(state, "remove_bg")
            self.keys.replace()
            from angelo_agent import markup_overlay
            with mock.patch.object(markup_overlay, "say", lambda state_, text: said.append(str(text))), \
                    mock.patch.object(host.me, "prompt", lambda action: ""), \
                    mock.patch.object(host.me, "options", lambda *a: {}):
                angelo_guard_twin.harness(host._start, state, "remove_bg", MODELS["IMAGE"], {"id": "r", "path": "p",
                                                                                          "name": "p"})
        self.assertTrue(any("key changed after you opened Generate" in s for s in said), said)

    def test_the_key_the_surface_showed_is_sent(self):
        with self.assertRaises(AssertionError) as reached:   # Past the key check, to the library (stopped here).
            angelo_guard_twin.harness(self.ops.start_job, "IMAGE", "a cat", MODELS["IMAGE"], "", {}, [],
                                      scope="old-key")
        self.assertIn("sent on a replaced key", str(reached.exception))

    def test_a_caller_that_says_nothing_sends_nothing_visibly(self):
        """No scope at all (a caller that showed nothing): refused with a reason, never a TypeError (orchestrator)."""
        with self.assertRaises(ValueError) as raised:
            angelo_guard_twin.harness(self.ops.start_job, "IMAGE", "a cat", MODELS["IMAGE"], "", {}, [])
        self.assertIn("didn't say which account key", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
