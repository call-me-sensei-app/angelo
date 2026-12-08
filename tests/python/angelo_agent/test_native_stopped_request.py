# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A request the host ended at a failure: what failed in the person's terms, what became of the scene, the ways out.

The model wrote its last words before the failure, so they can read as done (2026-11-26 build-accuracy, Opus 5.5
garden bed). ``plan_recovery.ended_row`` marks the row with the failed step's facts (``stopped_request``) and
``activity_text.notice_view`` draws it (``stopped_request.view``): UI/UX audit 2.2.0 AC-1 (name the object and the
change, list every failed check), AC-2 (Try again; Show what changed and Undo these changes where edits stay), AC-3
(the reply above it muted). No Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import activity_text, plan_recovery, stopped_request  # noqa: E402
from host_test_policy import required_skip  # noqa: E402

try:
    import numpy
except ImportError:   # The clearance's measure needs it (CI installs it; Blender bundles it).
    numpy = None

PROBLEM = "material_principled (operation 2) on $bed: the program planned this material for slot 0 (VALIDATION)"


def program(*operations):
    return {"tool": "angelo_scene_program", "arguments": {"mode": "APPLY", "operations": list(operations)}}


def op(kind, target=None, **parameters):
    return {"kind": kind, "target": target, "parameters": parameters}


def ended(changed=False, checkpoint="cp-1", result=None, calls=None):
    result = result or {"success": False, "error": PROBLEM, "failed_operation": {"index": 2, "kind": "material_principled"},
                        "operation_results": [{"kind": "create_primitive", "alias": "$bed", "object": "Raised Bed"}]}
    calls = calls or [program(op("create_primitive", name="Raised Bed", alias="bed"), op("modifier_apply", "$bed"),
                              op("material_principled", "$bed", name="Wood"))]
    run = SimpleNamespace(results=[result], refusals={}, failure=(PROBLEM, "failed"))
    controller = SimpleNamespace(_turn_mutated=changed, request_checkpoint=checkpoint)
    return plan_recovery.ended_row(calls, run, PROBLEM, controller)


class RowTests(unittest.TestCase):
    def test_the_row_says_the_request_stopped_and_names_the_step(self):
        row = ended()
        self.assertTrue(row["text"].startswith("The request stopped before it was finished: "))
        self.assertEqual(row["i18n"][0], plan_recovery.STOPPED)
        self.assertEqual({key: row["stopped_request"][key] for key in ("changed", "object", "family")},
                         {"changed": False, "object": "Raised Bed", "family": "material"})
        self.assertNotIn("undo_checkpoint", row, "nothing changed: nothing to undo")

    def test_edits_that_stay_carry_the_requests_snapshot(self):
        self.assertEqual(ended(changed=True)["undo_checkpoint"], "cp-1")


class SentenceTests(unittest.TestCase):
    def test_every_kind_of_change_names_its_object(self):
        cases = {"create_primitive": "make", "material_assign": "material", "modifier_add": "modifier",
                 "mesh_extrude": "shape", "transform": "place", "object_delete": "delete", "object_join": "join",
                 "object_convert": "convert", "keyframe_insert": "animate", "object_rename": "change"}
        for kind, family in cases.items():
            target = None if family == "make" else "$bed"
            self.assertEqual(stopped_request.family(kind, op(kind, target)), family, kind)
            text = stopped_request.sentence({"family": family, "object": "Raised Bed"})
            self.assertIn("“Raised Bed”", text, kind)
        self.assertEqual(stopped_request.sentence({"family": "material", "object": "Raised Bed"}),
                         "Angelo couldn't give “Raised Bed” its material.")

    def test_an_unknown_step_is_said_generally_never_guessed(self):
        row = ended(result={"success": False, "error": "boom"}, calls=[{"tool": "angelo_set_transform", "arguments": {}}])
        self.assertEqual((row["stopped_request"]["object"], row["stopped_request"]["family"]), (None, None))
        self.assertEqual(stopped_request.sentence(row["stopped_request"]), stopped_request.UNKNOWN)

    def test_a_target_the_program_made_is_named_by_the_program(self):
        result = {"success": False, "error": PROBLEM, "failed_operation": {"index": 1, "kind": "object_join"}}
        row = ended(result=result, calls=[program(op("create_primitive", name="Lamp", alias="lamp"),
                                                  op("object_join", "$lamp", sources=["$pole"]))])
        self.assertEqual(row["stopped_request"]["object"], "Lamp")

    def test_failed_checks_read_in_the_persons_words(self):
        """Details say what did not come out as planned, about the object the person knows; never a check key, an
        $alias, an operation or a code (UI/UX audit AC-4)."""
        checks = [{"kind": "object_name", "target": "$bed", "passed": False, "status": "fail",
                   "observed": {"name": "Bed.001"}},
                  {"kind": "dimensions", "target": "$bed", "passed": False, "status": "fail", "observed": {}},
                  {"kind": "object_exists", "target": "$bed", "passed": False, "status": "fail",
                   "observed": {"exists": False}},
                  {"kind": "material_values", "target": "$bed", "passed": False, "status": "inconclusive",
                   "reason": "Unsupported read-only observation"},
                  {"kind": "transform", "target": "$bed", "passed": True, "status": "pass"}]
        result = {"success": False, "error": PROBLEM, "failed_operation": {"index": 2, "kind": "material_principled"},
                  "checks": [{"checks": checks}]}
        details = activity_text.notice_view(ended(result=result))["details"]
        self.assertEqual(details.split("\n"), [
            "Checks that didn't pass:", "• “Raised Bed” is named “Bed.001”, not as planned.",
            "• The size or placement of “Raised Bed” isn't as planned.", "• “Raised Bed” isn't in the scene.",
            "• Angelo couldn't confirm a check of “Raised Bed”."])
        for technical in ("object_name", "$bed", "VALIDATION", "operation", "material_principled"):
            self.assertNotIn(technical, details)

    def test_the_hosts_text_is_copied_never_shown(self):
        """The exact text (each failed check as the host wrote it, then the host's own words) is one Copy away for a
        support report; Details stay the person's."""
        result = {"success": False, "error": PROBLEM, "failed_operation": {"index": 2, "kind": "material_principled"},
                  "checks": [{"checks": [{"kind": "object_name", "target": "$bed", "passed": False, "status": "fail",
                                          "observed": {"name": "Bed.001"}}]}]}
        view = activity_text.notice_view(ended(result=result))
        copy = [action for action in view["actions"] if action[0] == "copy"]
        self.assertEqual(len(copy), 1)
        self.assertEqual(copy[0][2], "Copy Technical Details")
        self.assertIn("object_name $bed", copy[0][1])
        self.assertIn("The request stopped before it was finished: " + PROBLEM, copy[0][1])
        self.assertNotIn(PROBLEM, view["details"])

    def test_no_failed_check_means_no_details_never_the_raw_text(self):
        row = ended()
        self.assertIsNone(activity_text.notice_view(row)["details"])
        self.assertEqual(activity_text.notice_details(activity_text.notice_view(row), row), "")
        plain = {"role": "error", "text": "boom"}   # A view that says nothing about Details keeps the row's own text.
        from unittest import mock
        console = SimpleNamespace(display_text=lambda message: message["text"])   # The real one needs bpy.
        with mock.patch.dict(sys.modules, {"angelo_agent.console": console}):
            self.assertEqual(activity_text.notice_details({"body": "Something failed"}, plain), "boom")

    def test_every_check_kind_has_the_persons_words(self):
        from angelo_agent.validation_spec import CHECK_VARIANTS
        kinds = {variant["properties"]["kind"]["const"] for variant in CHECK_VARIANTS} | {"node_graph"}
        self.assertEqual(sorted(kinds - set(stopped_request.CHECK_GROUPS)), [])
        self.assertTrue(set(stopped_request.CHECK_GROUPS.values()) <= set(stopped_request.CHECK_LINES))

    def test_spatial_checks_read_as_what_they_measured(self):
        """Wave 4's spatial checks (W-21), through the notice's own facts: a cross-section reads as the cross-section
        (the mesh may be right and off the plane), a clearance as being too close; a check whose object, or the object
        it measured against, is gone reads as that object missing, never as too close (Codex review of 51bd76e6be8)."""
        calls = [program(op("create_primitive", name="Beam", alias="beam"), op("create_primitive", name="Post",
                                                                                alias="post"))]
        made = [{"kind": "create_primitive", "alias": "$beam", "object": "Beam"},
                {"kind": "create_primitive", "alias": "$post", "object": "Post"}]

        def line(check):
            result = {"success": False, "operation_results": made, "checks": [dict(check, passed=False)]}
            found = stopped_request.facts(calls, [result])
            return stopped_request.check_line(found["checks"][0])

        self.assertEqual(line({"kind": "mesh_section", "target": "$beam", "status": "fail", "observed": {"area": 1}}),
                         "The cross-section of “Beam” isn't as planned.")
        self.assertEqual(line({"kind": "mesh_clearance", "target": "$beam", "other": "$post", "status": "fail",
                               "observed": {"min_gap": 0.0}}),
                         "“Beam” is closer to another object than planned, or overlaps it.")
        self.assertEqual(line({"kind": "mesh_clearance", "target": "$beam", "other": "$post", "status": "fail",
                               "observed": {"other_exists": False}}), "“Post” isn't in the scene.")
        for kind in ("mesh_section", "mesh_clearance", "dimensions"):
            self.assertEqual(line({"kind": kind, "target": "$beam", "status": "fail",
                                   "observed": {"exists": False, "target_exists": False}}), "“Beam” isn't in the scene.", kind)
        # Through the host's own receipts (Codex review of af260d09a21): verify() names the clearance's other; a
        # missing shape key on a mesh that is there is its shape, never the mesh missing; a gone target is missing.
        from angelo_agent.scene_validation import VerificationContext, verify
        beam = SimpleNamespace(name="Beam", type="MESH", data=SimpleNamespace(shape_keys=None))
        context = VerificationContext({"$beam": beam}, [beam])

        def receipt(check):
            return line(verify(context, [check])["checks"][0])

        self.assertEqual(receipt({"kind": "shape_key", "target": "$beam", "name": "Smile"}),
                         "The shape of “Beam” isn't as planned.")
        self.assertEqual(line(verify(VerificationContext({}, []), [{"kind": "shape_key", "target": "$beam",
                                                                     "name": "Smile"}])["checks"][0]),
                         "“Beam” isn't in the scene.")
        # A link left in a graph reads as that graph's, from the host's own receipt (verify_absent_links): the
        # World's is the scene's, a geometry modifier's its own.
        from angelo_agent.program_node_link_checks import verify_absent_links
        for owned, words in (({"world": True}, "A setting of the scene isn't as planned."),
                             ({"modifier": "GeometryNodes"}, "The modifiers of “Beam” aren't as planned."),
                             ({"material": "Steel"}, "The material of “Beam” isn't as planned.")):
            row = verify_absent_links(None, dict(owned, kind="node_graph", target="$beam"), {"absent": []})
            self.assertEqual(line(row), words, owned)

    @unittest.skipIf(numpy is None, required_skip("NumPy is installed in CI and bundled with Blender"))
    def test_a_clearance_whose_other_is_gone_names_it(self):
        """Through verify()'s own receipt (Codex review of af260d09a21): a failed clearance keeps its other, so a
        gone comparison object is named; a passing one carries none (receipts attribute as before)."""
        from angelo_agent.scene_validation import VerificationContext, verify
        beam = SimpleNamespace(name="Beam", type="MESH", data=SimpleNamespace(shape_keys=None))
        made = [{"kind": "create_primitive", "alias": "$beam", "object": "Beam"},
                {"kind": "create_primitive", "alias": "$post", "object": "Post"}]
        calls = [program(op("create_primitive", name="Beam", alias="beam"), op("create_primitive", name="Post",
                                                                                alias="post"))]
        row = verify(VerificationContext({"$beam": beam}, [beam]), [{"kind": "mesh_clearance", "target": "$beam",
                                                                    "other": "$post", "min_gap": 0.1}])["checks"][0]
        self.assertEqual(row["other"], "$post")
        found = stopped_request.facts(calls, [{"success": False, "operation_results": made, "checks": [row]}])
        self.assertEqual(stopped_request.check_line(found["checks"][0]), "“Post” isn't in the scene.")

    def test_check_lines_are_drawn_in_the_persons_language(self):
        from unittest import mock
        result = {"success": False, "error": PROBLEM, "failed_operation": {"index": 2, "kind": "material_principled"},
                  "checks": [{"checks": [{"kind": "modifier_values", "target": "$bed", "passed": False,
                                          "status": "fail", "observed": {}}]}]}
        with mock.patch.object(stopped_request, "iface_", lambda template, **fields: ("[xx] " + template).format(**fields)):
            details = activity_text.notice_view(ended(result=result))["details"]
        self.assertIn("• [xx] The modifiers of “Raised Bed” aren't as planned.", details)

    def test_a_row_stored_before_the_words_keeps_its_lines(self):
        """Rows saved by an earlier build hold the host's line; they still draw, as written."""
        row = ended()
        row["stopped_request"]["checks"] = ["object_name “Raised Bed” — named Bed.001"]
        self.assertIn("• object_name “Raised Bed” — named Bed.001", activity_text.notice_view(row)["details"])


class DecisionTests(unittest.TestCase):
    """The person's own Decline ended the request: the notice says it as theirs, translated, never as something Angelo
    couldn't do nor as the model-facing error, keeps the ways out that fit, and says what ran before it stays
    (2026-11-26: 40 of 44 real declines ended with only "The user declined this operation. Do not repeat it.")."""

    DECLINED = {"success": False, "error_code": "DECLINED",
                "error": "The user declined this operation. Do not repeat it."}
    MOVED = {"success": True, "scene_changed": True, "operation_results": []}
    EXPORTED = {"success": True, "scene_changed": False, "path": "out.glb"}   # A file written, the scene unchanged.

    def declined(self, before=(), host=None):
        """The row a Decline ends a plan with, after the plan's earlier step results ``before``."""
        calls = [program(op("transform", "$bed"))] * (len(before) + 1)
        host = host or SimpleNamespace(_turn_mutated=True, request_checkpoint="cp-1")
        run = SimpleNamespace(results=list(before) + [dict(self.DECLINED)], refusals={}, failure=(PROBLEM, "failed"))
        return plan_recovery.ended_row(calls, run, PROBLEM, SimpleNamespace(host=host))

    def test_the_decline_is_said_as_the_persons_and_claims_nothing_else(self):
        """Whatever ran before it (a scene edit, a file-only export, nothing), the card says what did not run, offers
        no Try Again (it would ask for the declined step again) and no scene action: which earlier edits are Angelo's
        is not known reliably (Codex r3 of 9f7034afeda: a script's own change report, a view observing the person's
        edit, a worker's part snapshot), and R1's plain row offered none either."""
        for before in ((), (self.MOVED,), (self.EXPORTED,)):
            row = self.declined(before)
            view = activity_text.notice_view(row)
            with self.subTest(before=before):
                self.assertEqual(row["text"], stopped_request.DECISION_ROWS["DECLINED"])
                self.assertNotIn("undo_checkpoint", row)
                self.assertEqual(view["headline"], stopped_request.DECISION_HEADLINES["DECLINED"])
                self.assertEqual(view["body"], stopped_request.DECISION_ROWS["DECLINED"])
                self.assertNotIn("couldn't", view["headline"] + view["body"])
                self.assertNotIn("user", view["body"].lower())
                self.assertEqual([action[0] for action in view["actions"]], ["copy"])
                self.assertIn(PROBLEM, view["actions"][-1][1])   # The host's words (ended_row's): copied, not shown.
                past = activity_text.notice_view(dict(row, _past=True, _row=id(row)))   # History keeps its account.
                self.assertEqual(past["body"], view["body"])

    def test_a_decline_recorded_before_error_codes_is_still_the_persons(self):
        row = ended(result={"success": False, "error": "The user declined this operation. Do not repeat it."})
        self.assertEqual(row["stopped_request"]["decision"], "DECLINED")

    def test_an_expiry_is_not_said_as_never_run(self):
        """An EXPIRED result is also a step that started and ran out of time (a Library download that failed, a Studio
        video past the chat's deadline): the result cannot say the step didn't run (call_ended), so it is no decision
        (Codex r1 MUST 2), and its stored row stays R1's plain row (kept_fields: r2 MUST 1-2)."""
        for result in ({"success": False, "error_code": "EXPIRED", "expired": True, "error": "Download failed"},
                       {"success": False, "error": PROBLEM, "expired": False}):
            with self.subTest(result=result):
                row = ended(result=result)
                self.assertNotIn("decision", row["stopped_request"])
                self.assertNotIn("stopped_request", stopped_request.kept_fields(row, str))

    def test_the_stored_row_keeps_a_declines_notice_redacted(self):
        """The controller rebuilds a message event's row (Codex r1 MUST 1: the notice's facts were dropped, so the chat
        showed a plain row): kept_fields keeps a Decline's, every text through the controller's redaction."""
        row = self.declined((self.MOVED,))
        kept = stopped_request.kept_fields(dict(row, notice=True), lambda text: text.replace("$bed", "<x>"))
        self.assertTrue(kept["notice"])
        self.assertEqual(kept["stopped_request"]["decision"], "DECLINED")
        self.assertIn("on <x>:", kept["stopped_request"]["reason"])
        self.assertEqual(stopped_request.kept_fields({"role": "user", "stopped_request": {}}, str), {})

    def test_the_codex_route_says_the_decline_too(self):
        """codex_plan ended a declined plan with the host's English error (Codex r1 MUST 6): decision_row is shared."""
        row = stopped_request.decision_row([program(op("transform", "$bed"))], [dict(self.DECLINED)], "x",
                                           SimpleNamespace(_turn_mutated=False))
        self.assertEqual(row["text"], stopped_request.DECISION_ROWS["DECLINED"])
        self.assertIsNone(stopped_request.decision_row([], [{"error": "Document changed"}], "x"))


class ViewTests(unittest.TestCase):
    def test_nothing_changed_offers_try_again(self):
        row = ended()
        view = activity_text.notice_view(row)
        self.assertEqual(view["tone"], "amber")
        self.assertTrue(view["body"].startswith("Angelo couldn't give “Raised Bed” its material. "))
        self.assertIn("Nothing was built", view["body"])
        self.assertEqual([action[0] for action in view["actions"]], [stopped_request.TRY_AGAIN, "copy"])
        self.assertEqual(view["actions"][0][2], "Try Again")   # Control labels are Title Case (house rule, AC-5).
        self.assertEqual(view["actions"][0][1], (id(row),))

    def test_kept_changes_can_be_shown_and_undone_in_one_step(self):
        view = activity_text.notice_view(ended(changed=True))
        self.assertEqual(view["tone"], "coral")
        self.assertIn("stays in your scene", view["body"])
        self.assertEqual([(action[0], action[1]) for action in view["actions"][1:3]],
                         [(stopped_request.SHOW_CHANGES, view["actions"][1][1]), ("restore", "cp-1")])
        self.assertEqual([action[2] for action in view["actions"]],
                         ["Try Again", "Show What Changed", "Undo These Changes", "Copy Technical Details"])

    def test_a_past_notice_has_no_ways_out(self):
        """An older stopped request is behind later work: Try again would resend it, Undo would undo that work too.
        Copy changes nothing, so the host's text of an older request stays reachable (break-it F2 N-5)."""
        row = ended(changed=True)
        view = activity_text.notice_view(dict(row, _past=True, _row=id(row)))
        self.assertEqual([action[0] for action in view["actions"]], ["copy"])
        self.assertIn(row["text"], view["actions"][0][1])

    def test_a_past_notice_keeps_its_account_of_what_happened(self):
        """Audit #260: a notice's account is history, never its place in the chat. After a later message, a request
        whose edits stayed still says so (it read "nothing changed" and "Nothing was built"); only the ways out that
        are no longer safe go. Every state a stored row can be in, both places."""
        for changed in (False, True):
            for checkpoint in ("cp-1", None):
                for tried in (False, True):
                    row = ended(changed=changed, checkpoint=checkpoint)
                    if tried:
                        row["tried_again"] = True
                    latest = activity_text.notice_view(row)
                    past = activity_text.notice_view(dict(row, _past=True, _row=id(row)))
                    with self.subTest(changed=changed, checkpoint=checkpoint, tried=tried):
                        self.assertEqual({key: value for key, value in past.items() if key != "actions"},
                                         {key: value for key, value in latest.items() if key != "actions"})
                        self.assertEqual("stays in your scene" in past["body"], changed)
                        self.assertEqual("Nothing was built" in past["body"], not changed)
                        self.assertEqual([action[0] for action in past["actions"]], ["copy"])
                        self.assertEqual(past["actions"][-1], latest["actions"][-1])   # The same host text.

    def test_try_again_goes_once_pressed(self):
        row = ended()
        row["tried_again"] = True
        self.assertEqual([action[0] for action in activity_text.notice_view(row)["actions"]], ["copy"])


class DimTests(unittest.TestCase):
    def test_only_the_reply_before_a_stopped_request_is_muted(self):
        from angelo_agent.chat_blocks import _before_stopped
        earlier, last = {"role": "assistant", "text": "Done earlier."}, {"role": "assistant", "text": "Corrected plan."}
        rows = [{"role": "user", "text": "a"}, earlier, {"role": "user", "text": "b"}, last,
                {"role": "activity", "text": "x"}, ended()]
        self.assertEqual(_before_stopped(rows), {id(last)})
        self.assertEqual(_before_stopped(rows[:5]), set())


if __name__ == "__main__":
    unittest.main()
