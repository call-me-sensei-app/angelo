# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Claude's typed plan ends with the notice its own operations' results choose, through the provider's real plan loop
(``providers._run_plans``). No Blender or provider.

Review 7 of 556aedb8eaa: a cube plan runs as one ``angelo_apply_batch`` whose scene read-back (``changes``) is the
batch's own, while its child rows carry only names and places, so judging the children called a cube that was made
"Done"; a worker's progress report is left out of the batch, so the counts differed and a no-op said "Changes
applied". The plan loop is the product's; the runtime round and the native calls are the test's (as in
``test_native_worker_news_plans``).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from claude_protocol_fixtures import host  # noqa: E402
from angelo_agent import codex_plan, plan_notice  # noqa: E402
from angelo_agent.plan_validation import EMPTY_PLAN  # noqa: E402
from angelo_agent.protocol import RpcError  # noqa: E402
from angelo_agent.providers import ClaudeProvider  # noqa: E402

EMPTY = {"added": [], "removed": [], "modified": []}
CUBE = {"tool": "angelo_create_cube", "arguments": {"name": "Cube", "size": 1, "location": [0, 0, 0]}}
MOVE = {"tool": "angelo_set_transform", "arguments": {"object": "Cube", "location": [0, 0, 0]}}
SCRIPT = {"tool": "angelo_execute_python", "arguments": {"description": "Read the scene.", "code": "result = 1"}}
# A rendered look of the scene camera (one-shot; RENDERED renders the scene's own camera) and a valid standalone check.
VIEW = {"tool": "angelo_view", "arguments": {"views": ["SCENE_CAMERA"], "shading": "RENDERED"}}
VERIFY = {"tool": "angelo_scene_verify", "arguments": {"read_set": [], "checks": [
    {"kind": "object_count", "minimum": 0, "maximum": 0}]}}
PASSED = {"success": True, "passed": True, "status": "pass",
          "checks": [{"kind": "object_count", "passed": True, "status": "pass"}]}


def ending(operations, results, dispatched=None, images=(), turns=None):
    """The system notice Claude's plan of ``operations`` ends with, the native calls answering from ``results``
    (tool name to result); ``dispatched`` (a list) receives the name of each tool the host dispatched. ``images``: the
    image records a look's result yields (a successful render yields its view, which takes the plan to another round,
    answered here with an empty plan); ``turns`` (a list) receives each round's prompt."""
    from angelo_agent.provider_usage import record_runtime_round
    context = host()
    context.state["id"] = "lead"
    context.request_observation = Mock(side_effect=lambda callback: callback({"context_version": 2, "objects": []}))
    context.references.tool_images = Mock(return_value=list(images))   # A look's image records.
    provider = ClaudeProvider(context, {})
    rounds = [{"reply": "", "operations": list(operations), "verify": False},
              # An empty plan as the real _turn returns it (plan_validation.EMPTY_PLAN: nothing to run, no reply).
              {"reply": "", "operations": [], "verify": False, "problem": EMPTY_PLAN} if images else
              {"reply": "Done.", "operations": [], "verify": False}]

    def turn(*args, **_kwargs):
        record_runtime_round(context, claude=True)
        if turns is not None:
            turns.append(args[1] if len(args) > 1 else "")
        return rounds.pop(0)
    provider._turn = Mock(side_effect=turn)
    def native(tool, arguments, owner=None):
        if dispatched is not None:
            dispatched.append(tool)
        return dict(results.get(tool, {"context_version": 2, "objects": []}))
    provider._native_call = Mock(side_effect=native)
    try:
        provider.run(None, "Do it", observation={})
    except RpcError:
        pass
    said = [data.get("text") for kind, data in context.events if kind == "message" and data.get("role") == "system"]
    return [text for text in said if text in (plan_notice.NOTHING_CHANGED, plan_notice.FINISHED,
                                              codex_plan.NOT_CERTIFIED)]


class ClaudePlanEndingTests(unittest.TestCase):
    def test_a_batch_that_made_a_cube_says_changes_applied(self):
        batch = {"success": True, "operations": [{"name": "Cube", "location": [0, 0, 0]}],
                 "changes": dict(EMPTY, added=[{"name": "Cube"}])}
        self.assertEqual(ending([CUBE], {"angelo_apply_batch": batch}), [codex_plan.NOT_CERTIFIED])

    def test_a_batch_whose_read_back_shows_nothing_is_never_called_applied(self):
        batch = {"success": True, "operations": [{"name": "Cube", "location": [0, 0, 0]}], "changes": EMPTY}
        self.assertEqual(ending([MOVE], {"angelo_apply_batch": batch}), [plan_notice.FINISHED])

    def test_a_script_that_only_read_ends_done(self):
        # Never "scene unchanged" (review 13), never "Changes applied" (native-fbx-220).
        read = {"success": True, "result": 1, "output": "", "scene_changed": False}
        self.assertEqual(ending([SCRIPT], {"angelo_execute_python": read}), [plan_notice.FINISHED])

    def test_a_script_that_changed_the_world_says_changes_applied(self):
        world = {"success": True, "result": 1, "output": "", "changes": EMPTY, "world": {"type": "flat"}}
        self.assertEqual(ending([SCRIPT], {"angelo_execute_python": world}), [codex_plan.NOT_CERTIFIED])

    def test_a_script_whose_read_back_cannot_tell_ends_neutral(self):
        pixels = {"success": True, "result": 1, "output": "", "changes": EMPTY}   # e.g. an image's pixels
        self.assertEqual(ending([SCRIPT], {"angelo_execute_python": pixels}), [plan_notice.FINISHED])

    def test_a_look_that_saw_another_change_is_neither_applied_nor_unchanged(self):
        # Review 12 of fd24565f15f: a rendered look, then a passing standalone verification. The person moved an object
        # while the look rendered (changed_during_view), or add-on Python ran (scene_changed None), or the look is
        # clean: the plan ends a plain Done every time, and both tools reached the host.
        moved = {"success": True, "read_only": True, "scene_changed": True, "changed_during_view": ["Cube moved"]}
        unsure = {"success": True, "read_only": True, "scene_changed": None}
        clean = {"success": True, "read_only": True, "scene_changed": False}
        for look in (moved, unsure, clean):
            with self.subTest(look=look):
                dispatched = []
                self.assertEqual(ending([VIEW, VERIFY], {"angelo_view": look, "angelo_scene_verify": PASSED},
                                        dispatched), [plan_notice.FINISHED])
                self.assertEqual(dispatched, ["angelo_view", "angelo_scene_verify"])


    def test_after_a_rendered_image_the_next_round_still_ends_done(self):
        # Review 14 of 88613ca1a4a: a successful scene-camera render yields its view, so the plan goes to another round
        # with the image; an empty plan there settles with the host's closing notice (a plan that is not lookups only;
        # a standalone verification is not a lookup, plan_validation.lookups_only). Moved, uncertain or clean look:
        # Done; a result that proved a change: Changes applied. Never "scene unchanged".
        moved = {"success": True, "read_only": True, "scene_changed": True, "changed_during_view": ["Cube moved"]}
        unsure = {"success": True, "read_only": True, "scene_changed": None}
        clean = {"success": True, "read_only": True, "scene_changed": False}
        read = {"success": True, "result": 1, "output": "", "scene_changed": False}
        changed = dict(read, scene_changed=True)
        image = {"id": "render-1", "name": "Scene camera", "view": "SCENE_CAMERA"}
        for look in (moved, unsure, clean):
            for script, wanted in ((read, plan_notice.FINISHED), (changed, codex_plan.NOT_CERTIFIED)):
                with self.subTest(look=look, script=script):
                    dispatched, turns = [], []
                    results = {"angelo_execute_python": script, "angelo_view": look, "angelo_scene_verify": PASSED}
                    self.assertEqual(ending([SCRIPT, VIEW, VERIFY], results, dispatched, images=[image], turns=turns),
                                     [wanted])
                    self.assertEqual(dispatched, ["angelo_execute_python", "angelo_view", "angelo_scene_verify"])
                    self.assertEqual(len(turns), 2)
                    self.assertIn("render-1", turns[1])   # The image reached the second round.
            with self.subTest(look=look, look_and_check=True):   # The check is no lookup: host Done too.
                self.assertEqual(ending([VIEW, VERIFY], {"angelo_view": look, "angelo_scene_verify": PASSED},
                                        images=[image]), [plan_notice.FINISHED])


if __name__ == "__main__":
    unittest.main()
