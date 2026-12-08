# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A plan's alias collection reads each program as validated (every default filled), never the model's raw call.

2.3.0 R2 Mac GUI plan (plan_progress, everyday_turns): a model wrote a batch with only the keys it used (``array`` or
``mirror``, not both), and screen_plan collected the program's created aliases from the raw arguments, so
batch_spec.instance_count raised KeyError 'array' / 'mirror' and the whole agent turn failed on an unexpected error.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

from pathlib import Path
import sys
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[3] / "scripts/addons_core"), str(Path(__file__).resolve().parent)]

from angelo_agent.plan_validation import screen_plan  # noqa: E402
from angelo_agent.program_run import budget_calls  # noqa: E402
from angelo_agent.claude_evidence import ClaudeVisualEvidence  # noqa: E402

SIDE, OTHER_SIDE = ["FRONT", "BACK", "LEFT"], ["RIGHT", "TOP", "ISO"]


class _References:
    def tool_images(self, result):
        return []


def post_program(name, post_views):
    """An APPLY program that creates ``$post`` (an object of its own) and views it after commit."""
    return {"tool": "angelo_scene_program", "arguments": {
        "mode": "APPLY", "read_set": [], "write_set": [], "post_views": post_views, "operations": [
            dict(CREATE, parameters=dict(CREATE["parameters"], name=name))]}}

CREATE = {"kind": "create_primitive", "target": None, "parameters": {
    "primitive": "CUBE", "name": "Post", "alias": "post", "size": 1, "location": [0, 0, 0]}}


OBJ = "scn:" + "a" * 32 + ":7"
OTHER = "scn:" + "a" * 32 + ":9"
REV = "b" * 64


def plan(batch_parameters):
    """A one-operation plan: a program that makes a post and batches it with only ``batch_parameters`` (raw, as a
    model writes them). A follow-up lookup of a copy is added by the tests that need one."""
    first = {"tool": "angelo_scene_program", "arguments": {
        "mode": "APPLY", "read_set": [], "write_set": [], "operations": [
            CREATE, {"kind": "batch", "target": None, "parameters": dict(sources=["$post"], **batch_parameters)}]}}
    return [first]


def view(*targets):
    return {"tool": "angelo_view", "arguments": {"targets": list(targets), "views": ["FRONT"]}}


def lookup(alias):
    """A detail lookup of one object, which names it by an observed handle or a $alias created earlier in the plan."""
    return {"tool": "angelo_scene_object", "arguments": {"object": alias, "sections": ["TRANSFORM"], "limit": 10}}


class CanonicalAliasTests(unittest.TestCase):
    def test_a_raw_batch_missing_optional_keys_never_breaks_the_plan(self):
        for raw in ({"array": [{"step": [2, 0, 0], "count": 3}]}, {"mirror": "X"},
                    {"array": [{"step": [0, 2, 0], "count": 2}], "mirror": "Y"}):   # Held out: both given.
            with self.subTest(raw=raw):
                screened = screen_plan(plan(raw), None)
                self.assertEqual(screened.problems, [], screened.problems)

    def test_a_lookup_of_a_copy_is_dispatched_with_its_alias_intact(self):
        # Review r1 SHOULD: an empty problem list alone could also mean the screen refused the lookup.
        for follow in (view("$post_3"), lookup("$post_3")):
            screened = screen_plan(plan({"array": [{"step": [2, 0, 0], "count": 3}]}) + [follow], None)
            self.assertEqual(screened.problems, [], screened.problems)
            # A refused lookup keeps its slot in operations too: what runs is what dispatched() returns.
            self.assertEqual((screened.refused, screened.stops), ({}, {}))
            self.assertEqual(screened.dispatched()[1], follow)

    def test_an_arranges_copies_advance_the_batch_ordinal_as_the_program_does(self):
        # Review r1 SHOULD: the screen and the program share one alias definition; an object_arrange that copies takes
        # an ordinal, so a later batch of a declared object makes $copy2_0_2, never $copy1_0_2.
        program = {"tool": "angelo_scene_program", "arguments": {
            "mode": "APPLY", "read_set": [], "write_set": [{"handle": h, "revision": REV} for h in (OBJ, OTHER)],
            "operations": [
                {"kind": "object_arrange", "target": None,
                 "parameters": {"sources": [OBJ], "mode": "RING", "count": 3, "radius": 2}},
                {"kind": "batch", "target": None,
                 "parameters": {"sources": [OTHER], "array": [{"step": [3, 0, 0], "count": 3}]}}]}}
        screened = screen_plan([program, lookup("$copy2_0_2")], None)
        self.assertEqual(screened.problems, [], screened.problems)
        self.assertEqual((screened.refused, screened.stops), ({}, {}))
        self.assertEqual(screened.dispatched()[1], lookup("$copy2_0_2"))

    def test_two_programs_post_aliases_are_two_objects_in_the_view_budget(self):
        # Review r2 MUST: each program's $post is its own object; their post views cost twice, so a plan whose views
        # exceed the limit only when counted apart is rejected before either edit runs.
        both = [{"target": "$post", "views": SIDE}, {"target": "$post", "views": OTHER_SIDE}]
        apart = [{"targets": ["$post"], "views": SIDE}, {"targets": ["$post"], "views": OTHER_SIDE}]
        extra = {"tool": "angelo_view", "arguments": {"views": ["FRONT"], "shading": "WIREFRAME"}}
        plan = [post_program("Post A", both), post_program("Post B", apart), extra]   # 6 + 6 + 1 = 13 > 12.
        screened = screen_plan(plan, None, budget=ClaudeVisualEvidence(_References()).problem)
        self.assertTrue(screened.problems, "the plan runs two edits and then fails its last view")
        alone = screen_plan([post_program("Post A", both + apart), extra], None,
                            budget=ClaudeVisualEvidence(_References()).problem)
        self.assertEqual(alone.problems, [], "one program's one object, written two ways, costs once")

    def test_a_standalone_view_of_a_programs_object_shares_its_post_views_entries(self):
        # Review r2 MUST: a post view and a later angelo_view of the same object and angles are one entry each, both
        # canonical (defaults filled on both sides): 6 + the same 6 + 6 others = 12 fits.
        post = [{"targets": ["$post"], "views": SIDE}, {"targets": ["$post"], "views": OTHER_SIDE}]
        plan = [post_program("Post A", post),
                {"tool": "angelo_view", "arguments": {"targets": ["$post"], "views": SIDE}},
                {"tool": "angelo_view", "arguments": {"targets": ["$post"], "views": OTHER_SIDE}},
                {"tool": "angelo_view", "arguments": {"views": SIDE, "shading": "WIREFRAME"}},
                {"tool": "angelo_view", "arguments": {"views": OTHER_SIDE, "shading": "WIREFRAME"}}]
        screened = screen_plan(plan, None, budget=ClaudeVisualEvidence(_References()).problem)
        self.assertEqual(screened.problems, [], screened.problems)

    def _run_claude_plan(self, ops, handles_by_name):
        """Drive ``ops`` through ``ClaudeProvider.run`` with real ``validate_call`` capture checks."""
        import json
        import tempfile
        from unittest.mock import Mock
        from angelo_agent.controller import Controller
        from angelo_agent.providers import ClaudeProvider
        from angelo_agent.tool_specs import validate_call

        captured = []
        with tempfile.TemporaryDirectory() as directory:
            host = Controller(directory)
            try:
                def native(tool, arguments, *, owner):
                    if tool == "angelo_scene_program":
                        name = arguments["operations"][0]["parameters"]["name"]
                        handle = handles_by_name[name]
                        return {
                            "success": True, "status": "committed", "mode": "APPLY", "scene_changed": True,
                            "created_objects": {"post": handle},
                            "live_revisions": {"status": "COMMITTED",
                                               "objects": [{"alias": "post", "handle": handle, "name": name}]},
                            "checks": [],
                        }
                    if tool == "angelo_view":
                        checked = validate_call("angelo_view", arguments)
                        captured.append((list(checked["views"]), checked["resolution"], dict(arguments)))
                        records = []
                        for angle in arguments["views"]:
                            rec = host.references.new_observation(str(angle))
                            Path(rec["path"]).write_bytes(b"\x89PNG\r\n\x1a\nfixture")
                            records.append(dict(rec, view=angle))
                        return {"success": True, "views": records}
                    return {"objects": []}

                provider = ClaudeProvider(host, {})
                provider._turn = Mock(side_effect=[
                    {"reply": "", "operations": ops, "verify": True},
                    {"reply": "Verified.", "operations": [], "verify": False},
                ])
                provider._native_call = Mock(side_effect=native)
                status = provider.run(None, "Build and verify", observation={})
                round1 = provider._turn.call_args
                told = json.loads(round1.args[1].split("\n", 1)[1])["result"]
                return status, told, list(round1.kwargs["references"]), captured, provider._turn.call_count
            finally:
                host.close()

    def _run_codex_plan(self, ops, handles_by_name):
        """Drive ``ops`` through ``screen_plan`` + ``codex_plan._run`` with real ``validate_call`` capture checks."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from angelo_agent import codex_plan
        from angelo_agent.tool_specs import validate_call

        class _FakeRefs:
            def tool_images(self, result):
                return [{"id": entry["id"], "path": ""} for entry in result.get("views") or ()]

        captured, counter = [], [0]

        def native(_provider, _context, _fence, tool, arguments):
            if tool == "angelo_scene_program":
                name = arguments["operations"][0]["parameters"]["name"]
                handle = handles_by_name[name]
                return {
                    "success": True, "status": "committed", "mode": "APPLY", "scene_changed": True,
                    "created_objects": {"post": handle},
                    "live_revisions": {"status": "COMMITTED",
                                       "objects": [{"alias": "post", "handle": handle, "name": name}]},
                    "checks": [],
                }
            checked = validate_call("angelo_view", arguments)
            captured.append((list(checked["views"]), checked["resolution"], dict(arguments)))
            views = []
            for angle in arguments["views"]:
                counter[0] += 1
                views.append({"id": "img%d" % counter[0], "view": angle})
            return {"success": True, "views": views}

        evidence = ClaudeVisualEvidence(_FakeRefs())
        screened = screen_plan(ops, None, None, evidence.problem)
        context = SimpleNamespace(references=evidence.references)
        with patch.object(codex_plan, "_current", return_value=True), \
                patch.object(codex_plan, "_native_call", side_effect=native):
            _executed, results, failed = codex_plan._run(
                None, context, None, screened.dispatched(), codex_plan.OwnCommits(()), evidence)
        return screened, results, failed, evidence, captured

    def test_a_runner_keeps_one_image_per_view_whichever_way_it_was_asked(self):
        # Review r3 MUST / 0042 optional SHOULD: drive 6 post views -> the same 6 standalone (defaults omitted)
        # + 1 standalone-only angle -> 1 new post view through both Claude and Codex runners and assert success in
        # the final post-view receipt.
        ops = [
            post_program("Post A", [{"targets": ["$post"], "views": SIDE}, {"targets": ["$post"], "views": OTHER_SIDE}]),
            {"tool": "angelo_view", "arguments": {"targets": ["$post"], "views": SIDE}},
            {"tool": "angelo_view", "arguments": {"targets": ["$post"], "views": OTHER_SIDE}},
            {"tool": "angelo_view", "arguments": {"targets": ["$post"], "views": ["BOTTOM"]}},
            post_program("Post B", [{"targets": ["$post"], "views": ["FRONT"]}]),
        ]
        handles = {"Post A": OBJ, "Post B": OTHER}

        with self.subTest(runner="claude"):
            status, told, refs, captured, turns = self._run_claude_plan(ops, handles)
            self.assertEqual((status, turns), ("completed", 2))
            final_pv = told["operations"][4]["post_views"]
            self.assertEqual(len(final_pv), 1)
            self.assertTrue(final_pv[0]["success"], final_pv)
            self.assertEqual(final_pv[0].get("targets"), [OTHER])
            self.assertEqual(len(final_pv[0]["views"]), 1)
            self.assertEqual(len(refs), 8)
            self.assertTrue(any(views == ["BOTTOM"] and args.get("targets") == [OBJ]
                                for views, _res, args in captured))

        with self.subTest(runner="codex"):
            screened, results, failed, evidence, codex_captured = self._run_codex_plan(ops, handles)
            self.assertEqual((screened.problems, failed), ([], None))
            codex_pv = results[4]["post_views"]
            self.assertEqual(len(codex_pv), 1)
            self.assertTrue(codex_pv[0]["success"], codex_pv)
            self.assertEqual(codex_pv[0].get("targets"), [OTHER])
            self.assertEqual(len(codex_pv[0]["views"]), 1)
            self.assertEqual(len(evidence.requests), 8)
            self.assertTrue(any(views == ["BOTTOM"] and args.get("targets") == [OBJ]
                                for views, _res, args in codex_captured))

    def test_mixed_reference_and_front_shares_512_slot_through_12_slot_apply_plan(self):
        # Review 0048 MUST (forward mismatch): with adaptive resolution enabled, a mixed SOLID call [cam_ref, "FRONT"]
        # with no explicit resolution draws both at 512 px. Preflight and runtime must both key FRONT at 512 px so
        # repeating FRONT at 512 px + 9 distinct views + an APPLY program with 1 new post view fits in 12 slots and
        # returns a successful final post-view receipt (never LIMIT_EXCEEDED after commit).
        import uuid
        from unittest.mock import patch

        cam_ref = {"location": [0.0, -5.0, 1.0], "look_at": [0.0, 0.0, 0.0], "reference": str(uuid.UUID(int=1))}
        ops = [
            {"tool": "angelo_view", "arguments": {"views": [cam_ref, "FRONT"]}},
            {"tool": "angelo_view", "arguments": {"views": ["FRONT"], "resolution": 512}},
            {"tool": "angelo_view", "arguments": {"views": ["BACK", "LEFT", "RIGHT"]}},
            {"tool": "angelo_view", "arguments": {"views": ["TOP", "BOTTOM", "ISO"]}},
            {"tool": "angelo_view", "arguments": {"views": ["FRONT", "BACK", "LEFT"], "shading": "WIREFRAME"}},
            post_program("Post C", [{"targets": ["$post"], "views": ["FRONT"]}]),
        ]
        handles = {"Post C": OBJ}

        with patch.dict("os.environ", {"ANGELO_ADAPTIVE_VIEW_RESOLUTION": "1"}):
            with self.subTest(runner="claude"):
                status, told, refs, captured, turns = self._run_claude_plan(ops, handles)
                self.assertEqual((status, turns), ("completed", 2))
                self.assertEqual(captured[0][1], 512, "mixed [cam_ref, FRONT] captures at 512 px")
                self.assertEqual(captured[1][1], 512, "explicit 512 px FRONT repeat captures at 512 px")
                final_pv = told["operations"][5]["post_views"]
                self.assertEqual(len(final_pv), 1)
                self.assertTrue(final_pv[0]["success"], final_pv)
                self.assertEqual(final_pv[0].get("targets"), [OBJ])
                self.assertEqual(len(final_pv[0]["views"]), 1)
                self.assertEqual(len(refs), 12)
                # After the APPLY edit, the refreshed mixed 512 px FRONT and cam_ref slots stay at 512 px.
                refreshes = captured[6:]
                for views, res, args in refreshes:
                    if not args.get("targets") and args.get("shading", "SOLID") == "SOLID":
                        if "FRONT" in views or any(isinstance(v, dict) and "reference" in v for v in views):
                            self.assertEqual(res, 512, f"refreshed 512 px slot downgraded: {(views, res, args)}")

            with self.subTest(runner="codex"):
                screened, results, failed, evidence, codex_captured = self._run_codex_plan(ops, handles)
                self.assertEqual((screened.problems, failed), ([], None))
                self.assertEqual(codex_captured[0][1], 512)
                self.assertEqual(codex_captured[1][1], 512)
                codex_pv = results[5]["post_views"]
                self.assertEqual(len(codex_pv), 1)
                self.assertTrue(codex_pv[0]["success"], codex_pv)
                self.assertEqual(codex_pv[0].get("targets"), [OBJ])
                self.assertEqual(len(codex_pv[0]["views"]), 1)
                self.assertEqual(len(evidence.requests), 12)

    def test_canonical_keying_keeps_as_asked_arguments_on_refresh_and_stale(self):
        # Refresh and stale_views keep as-asked arguments while refresh grouping preserves each slot's effective
        # capture resolution: a 384 px FRONT and a 512 px reference pair never merge into a 512 px FRONT capture.
        import uuid
        from unittest.mock import patch
        from angelo_agent.tool_specs import validate_call

        class Images:
            def tool_images(self, result):
                return [{"id": "img%d" % i, "path": ""} for i in range(len(result["views"]))]

        with patch.dict("os.environ", {"ANGELO_ADAPTIVE_VIEW_RESOLUTION": "1"}):
            evidence = ClaudeVisualEvidence(Images())
            front = {"tool": "angelo_view", "arguments": {"views": ["FRONT"]}}
            lit_iso = {"tool": "angelo_view", "arguments": {"views": ["ISO"], "shading": "LIT"}}
            evidence.admit(front, {"views": ["FRONT"]})
            evidence.admit(lit_iso, {"views": ["ISO"]})
            evidence.invalidate()
            self.assertEqual(evidence.refresh_operations(), [lit_iso, front])
            report = evidence.refresh(
                lambda op: ({"error": "No viewport"} if op["arguments"].get("shading") == "LIT" else {"views": ["FRONT"]}),
                lambda: True)
            self.assertEqual(report["stale_views"], [{"tool": "angelo_view",
                                                      "arguments": {"views": ["ISO"], "shading": "LIT"},
                                                      "reason": "capture_failed", "error": "No viewport"}])
            evidence.admit({"tool": "angelo_view", "arguments": {"targets": [], "views": ["ISO"], "shading": "LIT",
                                                                 "resolution": 512}}, {"views": ["ISO"]})
            self.assertEqual((len(evidence.requests), evidence.dirty), (2, set()))

            cam_ref = {"location": [0.0, -5.0, 1.0], "look_at": [0.0, 0.0, 0.0], "reference": str(uuid.UUID(int=1))}
            mixed = ClaudeVisualEvidence(Images())
            mixed.admit({"tool": "angelo_view", "arguments": {"views": ["FRONT"]}}, {"views": ["FRONT"]})
            mixed.admit({"tool": "angelo_view", "arguments": {"views": [cam_ref]}}, {"views": ["REF"]})
            mixed.invalidate()
            refreshed = []

            def capture(op):
                checked = validate_call("angelo_view", op["arguments"])
                refreshed.append((list(checked["views"]), checked["resolution"]))
                return {"views": list(op["arguments"]["views"])}

            mixed.refresh(capture, lambda: True)
            self.assertEqual(len(refreshed), 2, "384 px FRONT and 512 px reference pair must refresh separately")
            front_res = next(res for views, res in refreshed if views == ["FRONT"])
            ref_res = next(res for views, res in refreshed if len(views) == 1 and isinstance(views[0], dict))
            self.assertEqual((front_res, ref_res), (384, 512))
            self.assertEqual((len(mixed.requests), mixed.dirty), (2, set()))

    def test_mixed_view_refresh_split_and_stale_preserve_effective_resolution(self):
        # Splitting a mixed [cam_ref, FRONT] (512 px) refresh under the time budget must keep FRONT at 512 px
        # (never downgrading to 384 px or leaking a dirty key), and grouping an explicit 384 px reference pair with
        # an omitted-resolution 384 px FRONT must capture both at 384 px while keeping FRONT's stale args as asked.
        import uuid
        from unittest.mock import patch
        from angelo_agent.tool_specs import validate_call

        class Images:
            def tool_images(self, result):
                return [{"id": "img%d" % i, "path": ""} for i in range(len(result["views"]))]

        cam_ref = {"location": [0.0, -5.0, 1.0], "look_at": [0.0, 0.0, 0.0], "reference": str(uuid.UUID(int=1))}
        with patch.dict("os.environ", {"ANGELO_ADAPTIVE_VIEW_RESOLUTION": "1"}):
            # 1) Deadline splits [cam_ref, FRONT] into two 1-view calls: both capture at 512 px and clear both slots.
            evidence = ClaudeVisualEvidence(Images())
            evidence.admit({"tool": "angelo_view", "arguments": {"views": [cam_ref, "FRONT"]}},
                           {"views": ["REF", "FRONT"], "timing": {"capture_wall_ms": 5600}})
            evidence.invalidate()
            now, calls = [100.0], []
            evidence.clock = lambda: now[0]

            def timed_capture(op):
                checked = validate_call("angelo_view", op["arguments"])
                calls.append((list(checked["views"]), checked["resolution"]))
                now[0] += 2.0 * len(checked["views"])
                return {"views": list(op["arguments"]["views"]),
                        "timing": {"capture_wall_ms": 2000 * len(checked["views"])}}

            report = evidence.refresh(timed_capture, lambda: True)
            self.assertNotIn("stale_views", report)
            self.assertEqual([len(views) for views, _res in calls], [1, 1])
            self.assertEqual([res for _views, res in calls], [512, 512])
            self.assertEqual((len(evidence.requests), evidence.dirty), (2, set()))

            # 2) Deadline expires after cam_ref: stale FRONT preserves its 512 px slot identity on replay.
            evidence.admit({"tool": "angelo_view", "arguments": {"views": [cam_ref, "FRONT"]}},
                           {"views": ["REF", "FRONT"], "timing": {"capture_wall_ms": 6800}})
            evidence.invalidate()
            now[0] = 200.0

            def slow_capture(op):
                checked = validate_call("angelo_view", op["arguments"])
                now[0] += 3.4 * len(checked["views"])
                return {"views": list(op["arguments"]["views"]),
                        "timing": {"capture_wall_ms": 3400 * len(checked["views"])}}

            stale_report = evidence.refresh(slow_capture, lambda: True)
            self.assertEqual(len(stale_report["stale_views"]), 1)
            stale_args = stale_report["stale_views"][0]["arguments"]
            self.assertEqual(validate_call("angelo_view", stale_args)["resolution"], 512)
            self.assertIsNone(evidence.problem([{"tool": "angelo_view", "arguments": stale_args}]))
            evidence.admit({"tool": "angelo_view", "arguments": stale_args}, {"views": ["FRONT"]})
            self.assertEqual((len(evidence.requests), evidence.dirty), (2, set()))

            # 3) Explicit 384 px reference pair + omitted-resolution 384 px FRONT: both refresh at 384 px, and a
            # failed FRONT keeps its original as-asked arguments without inheriting resolution=384.
            low = ClaudeVisualEvidence(Images())
            low.admit({"tool": "angelo_view", "arguments": {"views": [cam_ref], "resolution": 384}}, {"views": ["REF"]})
            low.admit({"tool": "angelo_view", "arguments": {"views": ["FRONT"]}}, {"views": ["FRONT"]})
            low.invalidate()
            low_calls = []

            def low_capture(op):
                checked = validate_call("angelo_view", op["arguments"])
                low_calls.append((list(checked["views"]), checked["resolution"]))
                return {"views": list(op["arguments"]["views"])}

            low.refresh(low_capture, lambda: True)
            self.assertTrue(all(res == 384 for _views, res in low_calls), low_calls)
            self.assertEqual((len(low.requests), low.dirty), (2, set()))
            low.invalidate()
            failed_report = low.refresh(lambda _op: {"error": "No viewport"}, lambda: True)
            stale_by_front = [entry for entry in failed_report["stale_views"] if entry["arguments"]["views"] == ["FRONT"]]
            self.assertEqual(stale_by_front, [{"tool": "angelo_view", "arguments": {"views": ["FRONT"]},
                                               "reason": "capture_failed", "error": "No viewport"}])

    def test_a_copying_arrange_takes_the_copies_check_ordinal_too(self):
        # Review r2 SHOULD: the derived copies check names the batch's copies as the program does ($copy2_...).
        from angelo_agent.batch_spec import checks
        operations = [
            {"kind": "object_arrange", "target": None,
             "parameters": {"sources": [OBJ], "mode": "RING", "count": 3, "radius": 2}},
            {"kind": "batch", "target": None, "parameters": {"sources": [OTHER], "array": [{"step": [3, 0, 0],
                                                                                          "count": 3}]}}]
        from angelo_agent.tool_specs import validate_call
        canonical = validate_call("angelo_scene_program", {
            "mode": "APPLY", "read_set": [], "write_set": [{"handle": h, "revision": REV} for h in (OBJ, OTHER)],
            "operations": operations})["operations"]
        found = checks(canonical, 1, frozenset({"batch"}))
        self.assertEqual([check["alias"] for check, _kinds in found], ["$copy2_0"])

    def test_one_post_view_written_two_ways_is_one_budget_entry(self):
        # Review r1 SHOULD: target and targets name the same view; the view budget counts the canonical request.
        program = post_program("Post", [{"target": "$post", "views": ["FRONT"]},
                                        {"targets": ["$post"], "views": ["FRONT"]}])
        first, second = budget_calls([program])[1:]
        self.assertEqual(first, second)
        self.assertEqual(first["arguments"]["targets"], ["$post@0"])   # The object program 0 created.


if __name__ == "__main__":
    unittest.main()
