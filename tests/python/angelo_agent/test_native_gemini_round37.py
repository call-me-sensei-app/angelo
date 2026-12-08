"""Round 37's findings on the Gemini subscription's boundary, under ruling (B) (an honest CLI, a hostile model): a
completion is Angelo's only by the CLI's structured name, never by its title, and never by a cut text; thinking passes
only with every name readable and no other kind; argument evidence is bounded per value and released with its turn;
an untracked report keeps nothing; a non-object ``arguments`` is never run as an empty call."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import antigravity_boundary  # noqa: E402
from angelo_agent import antigravity_session as session  # noqa: E402
from angelo_agent.antigravity_mcp import ToolServer  # noqa: E402

LISTED = ["angelo_create_cube", "angelo_inspect_scene"]
NAME = "mcp_angelo_angelo_create_cube"


class Round37(unittest.TestCase):
    def boundary(self):
        violations = []
        boundary = session.Boundary(LISTED, "angelo", {"model": "gemini-4-carbon", "mode": "default"},
                                    on_violation=lambda reason, fields: violations.append(reason))
        return boundary, violations

    def completed(self, served=True, **fields):
        """A completed report of call ``t1`` after Angelo's server admitted one ``angelo_create_cube`` call."""
        boundary, violations = self.boundary()
        if served:
            boundary.served("angelo_create_cube", {})
        boundary.update(dict({"sessionUpdate": "tool_call", "toolCallId": "t1", "status": "completed"}, **fields))
        return boundary, violations

    def test_a_completion_is_angelos_only_by_its_structured_name_never_its_title(self):
        for title in (NAME, "Run " + NAME, NAME + " " * 483 + "browser.open"):   # The last: r37 SHOULD 1's shape.
            for kind in ("other", ...):
                fields = {"title": title} if kind is ... else {"title": title, "kind": kind}
                with self.subTest(title=title[:40], kind=kind):
                    boundary, violations = self.completed(**fields)
                    self.assertEqual(len(violations), 1)   # Nobody's: the session ends, no credit is taken.
                    self.assertEqual(boundary._served["angelo_create_cube"], [{}])
        boundary, violations = self.completed(kind="other", name=NAME, title="Run " + NAME)   # The positive control.
        self.assertEqual(violations, [])
        self.assertEqual(boundary._served["angelo_create_cube"], [])

    def test_a_long_name_is_never_cut_into_angelos(self):
        for field in ("name", "_meta"):
            long_name = NAME + " " * 600
            fields = {"name": long_name} if field == "name" else {"_meta": {"toolName": long_name}}
            with self.subTest(field=field):
                boundary, violations = self.completed(kind="other", **fields)
                self.assertEqual(len(violations), 1)
                self.assertNotIn(long_name[:512], str(boundary._calls["t1"].get(field)))   # Never kept cut.

    def test_thinking_passes_only_with_every_name_readable_and_no_other_kind(self):
        boundary, violations = self.completed(served=False, kind="think", title="Thinking")
        self.assertEqual(violations, [])   # The positive control: plain thinking.
        for case in ({"name": "x" * 600}, {"_meta": {"toolName": "x" * 600}}, {"_meta": "not an object"}):
            with self.subTest(case=str(case)[:40]):
                boundary, violations = self.completed(served=False, kind="think", **case)
                self.assertEqual(len(violations), 1)
        boundary, violations = self.boundary()
        boundary.update({"sessionUpdate": "tool_call", "toolCallId": "t2", "kind": "execute", "status": "pending"})
        boundary.update({"sessionUpdate": "tool_call_update", "toolCallId": "t2", "kind": "think",
                         "status": "completed"})
        self.assertEqual(len(violations), 1)   # It said "execute" before: not thinking.

    def test_unreadable_kinds_and_statuses_are_judged_not_raised(self):
        boundary, violations = self.boundary()
        for value in ({"a": 1}, ["x"], 7, "k" * 600):
            boundary.update({"sessionUpdate": "tool_call", "toolCallId": "u%r" % (value,), "kind": value,
                             "status": value})
        self.assertEqual(violations, [])   # Never completed: nothing ran yet, and nothing raised.

    def test_evidence_is_bounded_per_value_and_released_with_its_turn(self):
        boundary, _ = self.boundary()
        part = {"code": "x" * int(antigravity_boundary.CALL_BYTES * 0.6)}
        boundary.update({"sessionUpdate": "tool_call", "toolCallId": "e1", "kind": "other", "status": "pending",
                         "name": NAME, "rawInput": part, "args": part})
        self.assertFalse(boundary._calls["e1"].get("overflow"))   # Each value within the bound.
        self.assertGreater(boundary._retained, antigravity_boundary.CALL_BYTES)
        boundary.new_turn()   # Never creditable now: its evidence goes.
        self.assertEqual(boundary._retained, 0)
        boundary.update({"sessionUpdate": "tool_call", "toolCallId": "e2", "kind": "other", "status": "pending",
                         "rawInput": {"code": "x" * (antigravity_boundary.CALL_BYTES + 1)}})
        self.assertTrue(boundary._calls["e2"].get("overflow"))

    def test_an_untracked_report_keeps_no_evidence_and_is_never_credited(self):
        for identity in (["t1"], None, True, 1.5):
            with self.subTest(identity=identity):
                boundary, violations = self.boundary()
                boundary.served("angelo_create_cube", {})
                boundary.update({"sessionUpdate": "tool_call", "toolCallId": identity, "kind": "other",
                                 "status": "pending", "name": NAME, "rawInput": {"code": "x" * 1000}})
                self.assertEqual(boundary._retained, 0)
                boundary.update({"sessionUpdate": "tool_call", "toolCallId": identity, "kind": "other",
                                 "status": "completed", "name": NAME, "rawInput": {}})
                self.assertEqual(len(violations), 1)
                self.assertEqual(boundary._served["angelo_create_cube"], [{}])


class ToolArguments(unittest.TestCase):
    def test_non_object_arguments_are_refused_and_never_run(self):
        ran = []
        server = ToolServer("angelo0123456789ab", tools=lambda: [{"name": "angelo_create_cube"}],
                            calls=lambda identity, name, arguments, turn: ran.append(arguments) or {"content": []})
        for arguments in (["x"], "x", 3):
            with self.subTest(arguments=arguments):
                answer = server.message({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                         "params": {"name": "angelo_create_cube", "arguments": arguments}})
                self.assertEqual(answer["error"]["code"], -32602)
        self.assertEqual(ran, [])
        for params in ({"name": "angelo_create_cube"}, {"name": "angelo_create_cube", "arguments": None}):
            server.message({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": params})
        self.assertEqual(ran, [{}, {}])   # Omitted arguments: a call with none (MCP).


if __name__ == "__main__":
    unittest.main()
