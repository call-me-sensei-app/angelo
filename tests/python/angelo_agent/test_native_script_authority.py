# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A script's execution authority (``model_results.SCRIPT_AUTHORITY``: ``execution_mode``, ``confined``, ``consent``,
``stop_interruptible``) never reaches a model's copy of its result, failed or not, on every route that builds one: the
live copy (``model_results.model_result``, which Claude, Codex and worker runtimes read), the bounded history copy
(``handoff_model.model_result``) and route parity's own account of it (``route_parity.host_only``).

Why: a refused script's copy read ``"execution_mode":"trusted_unconfined","confined":false`` beside the confinement
refusal it had just met (found by the 2.2.0 attachments lane), a fact about the host that contradicts what happened.
What became of a failed edit (its error, its Undo facts) stays the model's; the raw result keeps the receipt."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import handoff_model, model_results, refusal_codes  # noqa: E402
from angelo_agent.handoff_json import HandoffBudget  # noqa: E402
import route_parity  # noqa: E402

TOOL = model_results.SCRIPT_TOOL
RECEIPT = {"execution_mode": "trusted_unconfined", "confined": False, "consent": "chat_session",
           "stop_interruptible": False, "consent_app": "Claude", "external_effects_undoable": False}
UNDO = {"undoable": True, "undo_available": True, "undo": "Undo removes what the script did."}


def failures():
    """A script result for each way one fails after it started: every refusal code, an uncoded error from the script
    itself (the confinement's own refusal), and a run that reports success False with no error text."""
    for code in sorted(refusal_codes.CODES):
        yield code, dict(RECEIPT, **UNDO, success=False, error_code=code, error="Refused (%s)." % code)
    yield "uncoded", dict(RECEIPT, **UNDO, success=False, output="",
                          error="ScriptConfined: An agent script can't open Angelo's private settings, keys, approvals "
                                "or connection records.")
    yield "success_false", dict(RECEIPT, **UNDO, success=False)


class ScriptAuthority(unittest.TestCase):
    def test_the_authority_fields_are_exactly_the_ones_the_host_stamps(self):
        # trusted_scripts.script_result stamps them, an External conversation's app too (review: consent_app was
        # stamped by a subscript and never stripped); a field added there is one here, or the test fails.
        from types import SimpleNamespace
        from unittest import mock
        from angelo_agent import worker_routing
        from angelo_agent.trusted_scripts import TrustedScripts
        call = SimpleNamespace(name=TOOL, executing=True, automatic=True, consent_kind="chat_session")
        with mock.patch.object(worker_routing, "worker_snapshots", lambda controller: False):
            stamped = TrustedScripts.script_result(SimpleNamespace(external_client="Claude"), call, {"success": False})
        self.assertEqual(set(stamped) - {"success", "external_effects_undoable"}, set(model_results.SCRIPT_AUTHORITY))
        self.assertTrue(set(model_results.SCRIPT_AUTHORITY) <= set(model_results.SCRIPT_BOOKKEEPING))

    def test_a_failed_script_s_copy_has_no_authority_and_keeps_what_became_of_it(self):
        for name, result in failures():
            with self.subTest(name):
                raw = copy.deepcopy(result)
                shown = model_results.model_result(TOOL, result)
                self.assertEqual(result, raw, "The raw result keeps its receipt")
                for field in model_results.SCRIPT_AUTHORITY:
                    self.assertNotIn(field, shown)
                for field in ("success", "error", "error_code", "external_effects_undoable", *UNDO):
                    if field in raw:
                        self.assertEqual(shown[field], raw[field], field)

    def test_the_history_copy_matches_the_live_copy(self):
        for name, result in [*failures(), ("succeeded", dict(RECEIPT, **UNDO, success=True, output=""))]:
            with self.subTest(name):
                history = handoff_model.model_result(TOOL, copy.deepcopy(result), budget=HandoffBudget(1000000))
                self.assertIsNone(history.reason)
                self.assertEqual(history.value, model_results.model_result(TOOL, copy.deepcopy(result)))
                for field in model_results.SCRIPT_AUTHORITY:
                    self.assertNotIn(field, history.value)

    def test_a_history_without_an_identifier_table_has_no_authority_either(self):
        # Review: routing.shared_context (voice threads, collaborators) and a handoff with no identifier table take
        # handoff_candidates' non-compact route, which skipped model_result; the strip now comes first on every route.
        from angelo_agent import routing
        for name, result in [*failures(), ("succeeded", dict(RECEIPT, **UNDO, success=True, output=""))]:
            with self.subTest(name):
                rows = [{"role": "activity", "status": "completed" if result.get("success") else "failed",
                         "tool": TOOL, "call_id": "c1", "result": result}]
                for text in (routing.shared_context(copy.deepcopy(rows)), routing.handoff(copy.deepcopy(rows))[0]):
                    for value in ("trusted_unconfined", '"confined"', '"consent_app"', '"consent":', '"stop_interruptible"'):
                        self.assertNotIn(value, text)
                    if result.get("error"):
                        self.assertIn(result["error"][:20], text)

    def test_route_parity_counts_them_as_host_fields_failed_or_not(self):
        for name, result in [*failures(), ("succeeded", dict(RECEIPT, success=True))]:
            with self.subTest(name):
                self.assertTrue(set(model_results.SCRIPT_AUTHORITY) <= route_parity.host_only(TOOL, result))
        failed = dict(RECEIPT, **UNDO, success=False, error="x")
        self.assertNotIn("undo_available", route_parity.host_only(TOOL, failed), "A failure's Undo facts stay")

    def test_other_tools_keep_fields_of_the_same_name(self):
        # Only a script's receipt is host bookkeeping; another tool's own "consent" or "confined" is its result.
        other = {"success": False, "error": "x", "consent": "asked", "confined": True}
        shown = model_results.model_result("angelo_download", copy.deepcopy(other))
        self.assertEqual((shown.get("consent"), shown.get("confined")), ("asked", True))


if __name__ == "__main__":
    unittest.main()
