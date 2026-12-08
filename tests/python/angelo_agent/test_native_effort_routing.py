# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Adaptive reasoning effort classification and integration (effort_routing, chat_settings, controller)."""

import suite_isolation  # noqa: F401

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import chat_settings, effort_routing  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402


def _model(identity="gpt-6.2-sol", efforts=("low", "medium", "high")):
    return {"id": identity, "name": identity, "default": True, "efforts": list(efforts),
            "fast_tier": None, "images": True}


class ClassifierTests(unittest.TestCase):
    def test_read_only_and_lookup_queries_classify_as_simple(self):
        prompts = [
            "What objects are in the scene?",
            "How many vertices does Cube have?",
            "List all materials.",
            "Where is the camera?",
            "Inspect the dimensions of Table",
            "Is there a light in the scene?",
        ]
        for text in prompts:
            with self.subTest(text=text):
                result = effort_routing.classify_turn(text)
                self.assertEqual(result.complexity, effort_routing.COMPLEXITY_SIMPLE, result)

    def test_read_only_approval_mode_classifies_as_simple(self):
        result = effort_routing.classify_turn("Tell me about the lighting setup", approval="READ_ONLY")
        self.assertEqual(result.complexity, effort_routing.COMPLEXITY_SIMPLE)

    def test_simple_single_object_edits_classify_as_simple(self):
        prompts = [
            "Move Cube to 1, 2, 3",
            "Rotate Sphere 45 degrees on Z",
            "Scale Chair by 1.5",
            "Hide Camera",
            "Rename Cube to Crate",
            "Delete Light",
            "Make Cube red",
            "Change the color of Sphere to blue",
        ]
        for text in prompts:
            with self.subTest(text=text):
                result = effort_routing.classify_turn(text)
                self.assertEqual(result.complexity, effort_routing.COMPLEXITY_SIMPLE, result)

    def test_standard_edits_modifiers_recipes_and_lighting_classify_as_standard(self):
        prompts = [
            "Add a bevel modifier to Cube with 0.05 width",
            "Set up three-point lighting for the scene",
            "Add an array modifier along X with count 5",
            "Create a simple wooden table",
            "Move Cube up by 2m and then scale it to 0.5",
            "Add a Cycles area light above the mug",
        ]
        for text in prompts:
            with self.subTest(text=text):
                result = effort_routing.classify_turn(text)
                self.assertEqual(result.complexity, effort_routing.COMPLEXITY_STANDARD, result)

    def test_complex_generation_scripts_architecture_images_and_escalation_classify_as_complex(self):
        prompts = [
            "Build a detailed medieval castle with towers and a courtyard",
            "Write a Python script using bmesh to generate a spiral staircase",
            "Create a procedural rock material with shader nodes",
            "Rig the character with an armature and IK legs",
            "Design a cozy modern living room interior from scratch",
            "Run a cloth simulation for the curtains",
        ]
        for text in prompts:
            with self.subTest(text=text):
                result = effort_routing.classify_turn(text)
                self.assertEqual(result.complexity, effort_routing.COMPLEXITY_COMPLEX, result)

    def test_reference_image_matching_always_complex(self):
        result = effort_routing.classify_turn("Make Cube match this", attachments=[{"mime": "image/png", "path": "ref.png"}])
        self.assertEqual(result.complexity, effort_routing.COMPLEXITY_COMPLEX)
        self.assertEqual(result.reason, "reference image matching")

    def test_long_read_only_prompt_with_negated_edit_phrase_stays_simple(self):
        prompt = (
            "Inspect every object in the scene and list their names, locations, dimensions, and materials in a clean "
            "markdown table. Include camera and lighting summaries as well. Do not change, edit, or modify anything "
            "in the scene; read only and answer concisely."
        )
        self.assertGreater(len(prompt), 200)
        result = effort_routing.classify_turn(prompt)
        self.assertEqual(result.complexity, effort_routing.COMPLEXITY_SIMPLE, result)

    def test_escalation_and_plan_mode_always_complex(self):
        self.assertEqual(effort_routing.classify_turn("Move Cube to 1, 2, 3", escalated=True).complexity,
                         effort_routing.COMPLEXITY_COMPLEX)
        self.assertEqual(effort_routing.classify_turn("Hide Cube", planning=True).complexity,
                         effort_routing.COMPLEXITY_COMPLEX)


class ChatSettingsIntegrationTests(unittest.TestCase):
    def _context(self, efforts=("low", "medium", "high"), *, adaptive=None, options=None):
        ctx = SimpleNamespace(
            state={"options": chat_settings.stored_options(options or {})},
            settings={"model": "gpt-6.2-sol"},
            models=[_model("gpt-6.2-sol", efforts)],
            adaptive_effort=adaptive,
            _last_effort_classification=None,
        )
        return ctx

    def test_auto_option_resolves_per_turn_without_breaking_pinned_efforts(self):
        ctx = self._context(options={"effort": "auto"})
        self.assertEqual(chat_settings.stored_options({"effort": "auto"})["effort"], "auto")
        self.assertEqual(chat_settings.carried_effort({"effort": "auto"}, _model()), "auto")

        low_opts = chat_settings.apply_adaptive_effort(ctx, ctx.state["options"], "codex", text="Hide Cube")
        self.assertEqual(low_opts["effort"], "low")

        med_opts = chat_settings.apply_adaptive_effort(ctx, ctx.state["options"], "codex",
                                                       text="Add a bevel modifier to Cube")
        self.assertEqual(med_opts["effort"], "medium")

        high_opts = chat_settings.apply_adaptive_effort(ctx, ctx.state["options"], "codex",
                                                        text="Build a detailed medieval castle")
        self.assertEqual(high_opts["effort"], "high")

        # Auto-escalation retries always promote to high.
        esc_opts = chat_settings.apply_adaptive_effort(ctx, ctx.state["options"], "codex",
                                                       text="Hide Cube", escalated=True)
        self.assertEqual(esc_opts["effort"], "high")

    def test_pinned_user_effort_never_overridden_even_when_adaptive_flag_on(self):
        ctx = self._context(adaptive=True, options={"effort": "medium"})
        out = chat_settings.apply_adaptive_effort(ctx, ctx.state["options"], "codex", text="Hide Cube")
        self.assertEqual(out["effort"], "medium")
        out_complex = chat_settings.apply_adaptive_effort(ctx, ctx.state["options"], "codex",
                                                          text="Build a detailed medieval castle")
        self.assertEqual(out_complex["effort"], "medium")

    def test_default_unset_effort_without_adaptive_preserves_shipping_default(self):
        ctx = self._context(adaptive=False, options={})
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ANGELO_ADAPTIVE_EFFORT", None)
            out = chat_settings.apply_adaptive_effort(ctx, ctx.state["options"], "codex", text="Hide Cube")
            self.assertEqual(out["effort"], "")
            self.assertEqual(chat_settings.request_effort(ctx, out, "codex"), "high")

    def test_adaptive_respects_model_advertised_efforts_and_claude_levels(self):
        # Model only offers medium & high: simple falls back to nearest offered ("medium").
        self.assertEqual(chat_settings.adaptive_effort("simple", _model("m", ("medium", "high"))), "medium")
        # Model only offers low & medium: complex clamps to "medium".
        self.assertEqual(chat_settings.adaptive_effort("complex", _model("m", ("low", "medium")),
                                                       chat_settings.CLAUDE_EFFORTS), "medium")

    def test_default_unset_effort_on_controller_uses_adaptive_with_kill_switch(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = Controller(directory)
            try:
                self.assertIsNone(controller.adaptive_effort)
                controller.models = [_model("gpt-6.2-sol", ("low", "medium", "high"))]
                controller.settings = {"model": "gpt-6.2-sol"}
                with patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("ANGELO_ADAPTIVE_EFFORT", None)
                    out = chat_settings.apply_adaptive_effort(controller, {}, "codex", text="Rename Cube to Box")
                    self.assertEqual(out["effort"], "low")
                    self.assertEqual(controller._last_effort_classification.complexity, "simple")
                # Kill-switch ANGELO_ADAPTIVE_EFFORT=0 restores shipping high default.
                with patch.dict(os.environ, {"ANGELO_ADAPTIVE_EFFORT": "0"}):
                    out_off = chat_settings.apply_adaptive_effort(controller, {}, "codex", text="Rename Cube to Box")
                    self.assertEqual(out_off["effort"], "")
                    self.assertEqual(chat_settings.request_effort(controller, out_off, "codex"), "high")
                # Explicit controller.adaptive_effort = False disables adaptive effort cleanly.
                controller.adaptive_effort = False
                out_disabled = chat_settings.apply_adaptive_effort(controller, {}, "codex", text="Rename Cube to Box")
                self.assertEqual(out_disabled["effort"], "")
                self.assertEqual(chat_settings.request_effort(controller, out_disabled, "codex"), "high")
            finally:
                controller.close()


if __name__ == "__main__":
    unittest.main()
