# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which ACP permission requests a Gemini subscription session allows (maintainer ruling 2026-12-01, "Yes, Angelo's
tools only", amending ruling (B)).

Antigravity CLI 1.5.21 asks before running an MCP tool its own safety check can't classify (its log, live proof
2026-12-01 21:45: ``agy_tool_safety ... unsupported_tool: mcp_angelo_angelo_create_cube``), although Angelo's settings
allow ``mcp(angelo/*)``. Angelo answers ``allow_once`` only when the request's tool call is exactly one of the tools
this session listed on Angelo's server (``antigravity_boundary.own_request``) and that option is offered; every other
request is rejected (``reject_once``, else ``reject_always``, else cancelled). The call still meets Angelo's own approval
when it reaches ``Controller.request_tool``; the deny rules and the native-tool kill are unchanged."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import antigravity_session as session  # noqa: E402

LISTED = ["angelo_create_cube", "angelo_inspect_scene"]   # This session's tools/list.
OPTIONS = [{"optionId": "a1", "kind": "allow_once"}, {"optionId": "a2", "kind": "allow_always"},
           {"optionId": "r1", "kind": "reject_once"}, {"optionId": "r2", "kind": "reject_always"}]
ALLOW, REJECT = {"outcome": "selected", "optionId": "a1"}, {"outcome": "selected", "optionId": "r1"}


def watch():
    return session.Boundary(LISTED, "angelo", {"model": "gemini-4-carbon", "mode": "default"},
                            on_violation=lambda reason, fields: None)


def ask(boundary, tool_call, options=OPTIONS, roster=LISTED, **extra):
    """The outcome Angelo answers; ``roster`` is what the provider gives for the published session's live turn."""
    params = dict({"sessionId": "s1", "options": options}, **extra)
    if tool_call is not ...:
        params["toolCall"] = tool_call
    return boundary.permission(params, roster)[1]["outcome"]


_IDS = iter(range(8024608435299398089, 8024608435299399089))


def call(name="mcp_angelo_angelo_create_cube", title=..., kind="other", identity=None, **fields):
    """A tool call shaped as Antigravity CLI 1.5.21 sent it in the live proof (2026-12-01 22:02: its keys args, kind,
    name, rawInput, sessionUpdate, status, title, toolCallId; title "Run <name>"; options allow_once and reject_once).
    ``name`` is the CLI's own tool name (``mcp_angelo_angelo_create_cube`` in its log and conversation store)."""
    if title is ...:
        title = "Run %s" % name if isinstance(name, str) else ...
    identity = "call_%d" % next(_IDS) if identity is None else identity   # A new call each time unless named.
    out = {"sessionUpdate": "tool_call", "toolCallId": identity, "title": title, "kind": kind, "status": "pending",
           "name": name, "args": {"name": "GeminiApproved"}, "rawInput": {"name": "GeminiApproved"}}
    out.update(fields)
    return {k: v for k, v in out.items() if v is not ...}


class OwnToolsOnly(unittest.TestCase):
    def test_a_1_5_21_shaped_request_for_an_own_tool_is_allowed_once(self):
        boundary = watch()
        for tool_call in (call(), call(kind=...), call(name="mcp__angelo__angelo_inspect_scene", status=...),
                          call(title="mcp_angelo_angelo_create_cube"), call(title=...),
                          call(name="angelo/angelo_create_cube", title="Run angelo_create_cube from MCP server angelo"),
                          call(_meta={"toolName": "mcp_angelo_angelo_create_cube"})):
            with self.subTest(tool_call=tool_call):
                self.assertEqual(ask(boundary, tool_call, [o for o in OPTIONS if o["kind"] in ("allow_once",
                                                                                            "reject_once")]), ALLOW)
        self.assertEqual([entry[0] for entry in boundary.allowed], ["angelo_create_cube", "angelo_create_cube",
                                                                    "angelo_inspect_scene", "angelo_create_cube",
                                                                    "angelo_create_cube", "angelo_create_cube",
                                                                    "angelo_create_cube"])
        self.assertEqual(boundary.denied, [])

    def assert_refused(self, cases):
        boundary = watch()
        for name, tool_call in cases.items():
            with self.subTest(name):
                self.assertEqual(ask(boundary, tool_call), REJECT)
        self.assertEqual(boundary.allowed, [])
        self.assertEqual(len(boundary.denied), len(cases))

    def test_a_present_field_of_the_wrong_type_or_a_finished_call_is_refused(self):
        self.assert_refused({
            "meta null": call(_meta=None), "title null": call(title=None), "kind null": call(kind=None),
            "status completed": call(status="completed"), "status failed": call(status="failed"),
            "status null": call(status=None), "status odd": call(status="done"),
            "title with punctuation": call(title="Run angelo_inspect_scene."),
            "title another server": call(title="Run mcp_blender_angelo_create_cube"),
            "title unknown tool": call(title="Run angelo_wipe_disk"),
            "title path": call(title="Run /bin/rm on angelo_create_cube")})

    def test_a_call_history_cannot_be_rewritten_or_moved(self):
        reports = {
            "foreign structured name": [{"name": "mcp_blender_angelo_create_cube"}],
            "foreign meta name": [{"_meta": {"toolName": "mcp_blender_x"}}],
            "native then other": [{"kind": "execute"}, {"kind": "other"}],
            "failed then pending": [{"status": "failed"}, {"status": "pending"}],
            "null meta": [{"_meta": None}]}
        for name, updates in reports.items():
            with self.subTest(name):
                boundary = watch()
                for update in updates:
                    boundary.update(dict({"sessionUpdate": "tool_call_update", "toolCallId": "call_1"}, **update))
                self.assertEqual(ask(boundary, call(identity="call_1")), REJECT)
        boundary = watch()   # Pending in an earlier turn: never this turn's call.
        boundary.update({"sessionUpdate": "tool_call", "toolCallId": "call_1", "kind": "other", "status": "pending",
                         "name": "mcp_angelo_angelo_create_cube"})
        boundary.new_turn()
        self.assertEqual(ask(boundary, call(identity="call_1")), REJECT)
        boundary = watch()   # Asked twice: one decision per call id.
        self.assertEqual(ask(boundary, call(identity="call_1")), ALLOW)
        self.assertEqual(ask(boundary, call(identity="call_1")), REJECT)
        boundary = watch()   # Refused once (no roster): never allowed later.
        self.assertEqual(ask(boundary, call(identity="call_1"), roster=()), REJECT)
        self.assertEqual(ask(boundary, call(identity="call_1")), REJECT)

    def test_an_allowed_call_completes_as_angelos_by_its_structured_name(self):
        """The 1.5.21 report sequence: the call named in a structured field and a "Run ..." title, allowed, served
        by Angelo's server, then a status-only completion: Angelo's, never a native tool."""
        violations = []
        boundary = session.Boundary(LISTED, "angelo", {"model": "gemini-4-carbon", "mode": "default"},
                                    on_violation=lambda reason, fields: violations.append(reason))
        boundary.update(dict(call(identity="call_live"), sessionUpdate="tool_call"))
        self.assertEqual(ask(boundary, call(identity="call_live")), ALLOW)
        boundary.served("angelo_create_cube", {"name": "GeminiApproved"})
        boundary.update({"sessionUpdate": "tool_call_update", "toolCallId": "call_live", "status": "completed"})
        self.assertEqual(violations, [])

    def test_a_served_call_is_credited_despite_the_clis_own_argument_keys(self):
        """Live proof 2026-12-01 22:44: agy 1.5.21 reported the approved call's arguments with its own
        ``toolSummary`` key, which it never sends to Angelo's server; exact equality reported it as a native tool.
        Arguments are now matched on the keys the tool's schema declares; a declared key that differs still is not
        Angelo's call."""
        from angelo_agent.antigravity_launch import _declared_arguments
        self.assertTrue({"name", "location", "size"} <= _declared_arguments("angelo_create_cube"))
        self.assertNotIn("toolSummary", _declared_arguments("angelo_create_cube"))
        served = {"location": [0, 0, 0], "name": "GeminiApproved", "size": 2}
        reported = dict(served, toolSummary="Create cube named GeminiApproved")
        for name, raw, broken in (("the CLI's own key", reported, False),
                                  ("a declared key changed", dict(reported, name="SomethingElse"), True),
                                  ("a declared key added", dict(reported, size=3), True)):
            with self.subTest(name):
                violations = []
                boundary = session.Boundary(LISTED, "angelo", {"model": "gemini-4-carbon", "mode": "default"},
                                            on_violation=lambda reason, fields: violations.append(reason),
                                            declared=_declared_arguments)
                identity = "call_%s" % len(name)
                boundary.update(dict(call(identity=identity, rawInput=raw, args=raw), sessionUpdate="tool_call"))
                self.assertEqual(ask(boundary, call(identity=identity, rawInput=raw, args=raw)), ALLOW)
                boundary.served("angelo_create_cube", served)
                boundary.update({"sessionUpdate": "tool_call_update", "toolCallId": identity, "status": "completed",
                                 "rawInput": raw})
                self.assertEqual(bool(violations), broken)

    def test_a_native_labelled_request_is_refused(self):
        self.assert_refused({kind: call(kind=kind) for kind in
                             ("read", "edit", "delete", "move", "search", "execute", "fetch", "think",
                              "switch_mode", "unknown-kind")})

    def test_a_lookalike_name_is_refused(self):
        self.assert_refused({name: call(name=name) for name in
                             ("mcp_angelo_angelo_create_cube_v2", "mcp_angelo_angelo_create_cub",
                              "mcp_angelo_Angelo_create_cube", "mcp_angel0_angelo_create_cube",
                              "mcp_angelo_angelo_create_cube; rm -rf ~", "Run mcp_angelo_angelo_create_cube",
                              "mcp_angelo_ angelo_create_cube", "MCP_ANGELO_ANGELO_CREATE_CUBE")})

    def test_the_same_name_on_another_server_or_bare_is_refused(self):
        self.assert_refused({name: call(name=name) for name in
                             ("mcp_blender_angelo_create_cube", "mcp__other__angelo_create_cube",
                              "other/angelo_create_cube", "angelo_create_cube", "create_cube")})

    def test_a_tool_this_session_did_not_list_is_refused(self):
        self.assert_refused({name: call(name=name) for name in
                             ("mcp_angelo_angelo_delete_scene", "mcp_angelo_angelo_run_script", "mcp_angelo_")})

    def test_a_title_alone_names_nothing_and_a_title_naming_another_tool_refuses(self):
        self.assert_refused({
            "title only": call(name=..., title="mcp_angelo_angelo_create_cube"),
            "title only, decorated": call(name=..., title="Run mcp_angelo_angelo_create_cube"),
            "title names another tool": call(title="Run mcp_angelo_angelo_inspect_scene"),
            "title names another bare": call(title="Run angelo_inspect_scene"),
            "title names two": call(title="mcp_angelo_angelo_create_cube then angelo/angelo_inspect_scene"),
            "title not text": call(title=["mcp_angelo_angelo_create_cube"])})

    def test_a_native_tool_labelled_like_an_angelo_tool_is_refused(self):
        self.assert_refused({kind: call(kind=kind, title="Run mcp_angelo_angelo_create_cube") for kind in
                             ("execute", "edit", "read", "fetch")})

    def test_a_missing_ambiguous_or_two_tool_call_is_refused(self):
        self.assert_refused({
            "no call id": call(identity=...), "empty call id": call(identity=""), "numeric call id": call(identity=7),
            "no name at all": call(name=..., title=...), "name not text": call(name=["mcp_angelo_angelo_create_cube"]),
            "two tools": call(_meta={"toolName": "mcp_angelo_angelo_inspect_scene"}),
            "meta another server": call(_meta={"toolName": "mcp_blender_angelo_create_cube"}),
            "meta bare": call(_meta={"tool_name": "angelo_create_cube"}),
            "meta names disagree": call(name=..., _meta={"toolName": "mcp_angelo_angelo_create_cube",
                                                         "name": "mcp_angelo_angelo_inspect_scene"}),
            "not an object": "mcp_angelo_angelo_create_cube", "empty": {}})
        boundary = watch()
        self.assertEqual(ask(boundary, ...), REJECT)   # No toolCall at all.
        self.assertEqual(boundary.allowed, [])

    def test_nothing_is_allowed_without_a_live_roster_or_beyond_it(self):
        boundary = watch()
        self.assertEqual(ask(boundary, call(), roster=()), REJECT)   # Not the published session's live turn.
        self.assertEqual(ask(boundary, call(), roster=["angelo_inspect_scene"]), REJECT)   # Not served or allowed now.
        self.assertEqual(ask(boundary, call(), roster=["angelo_create_cube", "angelo_other_tool"]), ALLOW)
        self.assertEqual(ask(watch(), call(name="mcp_angelo_angelo_other_tool"), roster=["angelo_other_tool"]),
                         REJECT)   # Served but never listed at launch (not one of the session's tools).

    def test_identity_is_exact(self):
        self.assert_refused({
            "name with space": call(name=" mcp_angelo_angelo_create_cube"), "trailing": call(name="mcp_angelo_angelo_create_cube "),
            "id spaces": call(identity=" call_1"), "id blank": call(identity="   "),
            "meta not object": call(_meta="mcp_angelo_angelo_create_cube"), "meta list": call(_meta=[1]),
            "name null": call(name=None, title=...), "kind list": call(kind=["other"]), "kind object": call(kind={"a": 1}),
            "kind empty": call(kind=""), "server underscore": call(name="angelo_angelo_create_cube"),
            "server dot": call(name="angelo.angelo_create_cube"), "server colon": call(name="angelo:angelo_create_cube"),
            "server double": call(name="angelo__angelo_create_cube"),
            "title names unrostered tool": call(title="Run mcp_angelo_angelo_inspect_scene")})

    def test_a_call_the_session_reported_as_something_else_is_refused(self):
        for name, report in {"native kind": {"kind": "execute"}, "another tool": {"title": "angelo/angelo_inspect_scene"},
                             "completed": {"status": "completed", "kind": "other"},
                             "meta another": {"_meta": {"toolName": "mcp_angelo_angelo_inspect_scene"}},
                             "meta malformed": {"_meta": "x"}}.items():
            with self.subTest(name):
                boundary = watch()
                boundary.update(dict({"sessionUpdate": "tool_call", "toolCallId": "call_1", "status": "pending"},
                                     **report))
                self.assertEqual(ask(boundary, call(identity="call_1")), REJECT)
        boundary = watch()   # Its own earlier pending report, naming the same tool: still allowed.
        boundary.update({"sessionUpdate": "tool_call", "toolCallId": "call_1", "status": "pending", "kind": "other",
                         "title": "Run mcp_angelo_angelo_create_cube"})
        self.assertEqual(ask(boundary, call(identity="call_1")), ALLOW)

    def test_an_option_id_two_options_share_is_never_chosen(self):
        shared = [{"optionId": "x", "kind": "allow_once"}, {"optionId": "x", "kind": "reject_once"}]
        self.assertEqual(ask(watch(), call(), shared), {"outcome": "cancelled"})
        self.assertEqual(ask(watch(), call(name="mcp_blender_angelo_create_cube"), shared), {"outcome": "cancelled"})
        twin = [{"optionId": "a", "kind": "allow_once"}, {"optionId": "a", "kind": "allow_always"},
                {"optionId": "r", "kind": "reject_once"}]
        self.assertEqual(ask(watch(), call(), twin), {"outcome": "selected", "optionId": "r"})
        odd = [{"optionId": "\ud800", "kind": "allow_once"}, {"optionId": "", "kind": "allow_once"},
               {"optionId": "r", "kind": "reject_once"}]
        self.assertEqual(ask(watch(), call(), odd), {"outcome": "selected", "optionId": "r"})

    def test_malformed_input_is_never_more_than_a_rejection(self):
        boundary = watch()
        for params in (None, [], "x", {"toolCall": call(), "options": "x"}, {"toolCall": call(kind=[1]), "options": OPTIONS},
                       {"toolCall": [call()], "options": OPTIONS}, {"options": [None, 3, {"kind": "allow_once"}]}):
            with self.subTest(params=params):
                outcome = boundary.permission(params, LISTED)[1]["outcome"]
                self.assertIn(outcome, (REJECT, {"outcome": "cancelled"}))
        self.assertEqual(boundary.allowed, [])

    def test_anything_that_cannot_be_read_is_cancelled_never_allowed(self):
        from unittest.mock import patch
        from angelo_agent import antigravity_boundary
        with patch.object(antigravity_boundary, "own_request", side_effect=RuntimeError("unreadable")):
            self.assertEqual(ask(watch(), call()), {"outcome": "cancelled"})

    def test_a_message_naming_a_member_twice_is_never_read(self):
        import json
        from angelo_agent import antigravity_rpc
        with self.assertRaises(ValueError):
            json.loads('{"sessionId": "other", "sessionId": "s1"}', object_pairs_hook=antigravity_rpc._unique_members)
        line = (b'{"jsonrpc": "2.0", "id": 9, "method": "session/request_permission", "params": {"sessionId": "s1",'
                b' "toolCall": {"toolCallId": "c", "kind": "execute", "kind": "other",'
                b' "name": "mcp_angelo_angelo_create_cube"}, "options": []}}')
        connection = antigravity_rpc.AcpConnection.__new__(antigravity_rpc.AcpConnection)
        self.assertEqual(antigravity_rpc.AcpConnection._dispatch(connection, line),
                         "a message with a member named twice")

    def test_the_served_roster_is_what_the_written_answer_carried(self):
        from angelo_agent.antigravity_mcp import ToolServer
        server = ToolServer("angelo", tools=lambda: [], calls=lambda *args: None)
        server.proved({"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                      {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "angelo_create_cube"}]}})
        self.assertEqual(server.served, frozenset({"angelo_create_cube"}))
        self.assertTrue(server.listed.is_set())
        server.proved({"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                      {"jsonrpc": "2.0", "id": 2, "result": {"tools": []}})
        self.assertEqual(server.served, frozenset())   # The last written answer, exactly.

    def test_allow_always_is_never_chosen(self):
        boundary = watch()
        always = [o for o in OPTIONS if o["kind"] != "allow_once"]
        self.assertEqual(ask(boundary, call(), always), REJECT)
        self.assertEqual(ask(boundary, call(), [o for o in OPTIONS if o["kind"] == "allow_always"]),
                         {"outcome": "cancelled"})
        self.assertEqual(boundary.allowed, [])


class Round34(unittest.TestCase):
    """Review r34's MUSTs (2026-12-01), each pinned here: the decision, the history and the wire."""

    def report(self, boundary, identity, at=None, **fields):
        boundary.update(dict({"sessionUpdate": "tool_call_update", "toolCallId": identity}, **fields), at)

    def test_malformed_history_never_validates_a_call(self):
        for name, fields in {"scalar meta naming the tool": {"_meta": "mcp_angelo_angelo_create_cube"},
                             "explicit null kind": {"kind": None}}.items():
            with self.subTest(name):
                boundary = watch()
                self.report(boundary, "c1", **fields)
                self.assertEqual(ask(boundary, call(identity="c1")), REJECT)
        boundary = watch()   # An unreadable first request decides its id: a corrected repeat is not approved.
        self.assertEqual(ask(boundary, call(identity="c2", status=[])), {"outcome": "cancelled"})
        self.assertEqual(ask(boundary, call(identity="c2")), REJECT)

    def test_a_title_or_tag_of_another_action_is_refused(self):
        self.assert_refused = OwnToolsOnly.assert_refused.__get__(self)
        self.assert_refused({"title of another action": call(title="browser"),
                             "dotted action": call(title="Run browser.open"),
                             "not a tool call": call(sessionUpdate="agent_message_chunk")})
        boundary = watch()
        self.report(boundary, "c3", title="Run browser.open", kind="other")
        self.assertEqual(ask(boundary, call(identity="c3")), REJECT)

    def test_a_decorated_foreign_title_never_takes_a_served_calls_credit(self):
        violations = []
        boundary = session.Boundary(LISTED, "angelo", {"model": "gemini-4-carbon", "mode": "default"},
                                    on_violation=lambda reason, fields: violations.append(reason))
        boundary.served("angelo_create_cube", {"name": "X"})
        self.report(boundary, "c4", kind="other", status="completed", name="mcp_angelo_angelo_create_cube",
                    title="Run mcp_other_angelo_create_cube", rawInput={"name": "X"})
        self.assertEqual(violations, [gemini_text().NATIVE_TOOL_RAN])

    def test_reports_of_one_call_are_bounded(self):
        boundary = watch()
        for index in range(200):   # The same report again adds nothing; distinct ones are capped.
            self.report(boundary, "c5", kind="other", status="pending", title="Run mcp_angelo_angelo_create_cube")
            self.report(boundary, "c6", kind="other", status="pending", name="mcp_angelo_angelo_x%d" % index)
        self.assertEqual(len(boundary._calls["c5"]["titles"]), 1)
        self.assertLessEqual(len(boundary._calls["c6"]["names"]), 64)
        self.assertTrue(boundary._calls["c6"].get("overflow"))
        self.assertEqual(ask(boundary, call(identity="c6")), REJECT)

    def test_a_report_belongs_to_the_turn_it_was_received_in_and_replays_never_qualify(self):
        boundary = watch()
        received = boundary.turn
        boundary.new_turn()
        self.report(boundary, "c6", at=received, kind="other", status="pending",
                    name="mcp_angelo_angelo_create_cube")   # Received in the earlier turn, recorded after it ended.
        self.assertEqual(ask(boundary, call(identity="c6")), REJECT)
        boundary.remember_replayed({"sessionUpdate": "tool_call", "toolCallId": "c7", "status": "pending"})
        self.assertEqual(ask(boundary, call(identity="c7")), REJECT)

    def credited(self, served, reported, declared):
        violations = []
        boundary = session.Boundary(LISTED, "angelo", {"model": "gemini-4-carbon", "mode": "default"},
                                    on_violation=lambda reason, fields: violations.append(reason), declared=declared)
        boundary.served("angelo_create_cube", served)
        self.report(boundary, "c8", kind="other", status="completed", name="mcp_angelo_angelo_create_cube",
                    title="Run mcp_angelo_angelo_create_cube", rawInput=reported)
        return not violations

    def test_arguments_are_matched_on_what_angelo_received_and_what_the_schema_declares(self):
        """Coordinator ruling 2026-12-01: (a) a report-only key the schema doesn't declare is ignored; (b) a differing
        declared key refuses; (c) a report-only declared key refuses; (d) a key Angelo received that the report lacks
        or changes refuses, also for a key the schema doesn't declare (additionalProperties); (e) the live capture."""
        from angelo_agent.antigravity_launch import _declared_arguments
        cube = {"location": [0, 0, 0], "name": "GeminiApproved", "size": 2}
        self.assertTrue(self.credited(cube, dict(cube, annotation="x"), _declared_arguments))            # (a)
        self.assertFalse(self.credited(cube, dict(cube, name="Other"), _declared_arguments))             # (b)
        self.assertFalse(self.credited({"name": "A"}, {"name": "A", "size": 2}, _declared_arguments))    # (c)
        open_schema = lambda name: frozenset({"name"})   # noqa: E731 - a tool that takes extra properties
        self.assertFalse(self.credited({"name": "A", "extra": 1}, {"name": "A"}, open_schema))           # (d) missing
        self.assertFalse(self.credited({"name": "A", "extra": 1}, {"name": "A", "extra": 2}, open_schema))   # changed
        live = {"location": [0, 0, 0], "name": "GeminiApproved", "size": 2,
                "toolSummary": "Create cube named GeminiApproved"}   # agy 1.5.21's report, 2026-12-01 22:44.
        self.assertTrue(self.credited(cube, live, _declared_arguments))                                  # (e)

    def test_the_wire_never_carries_an_ambiguous_request(self):
        from fake_acp_agent import Credentials, FakeAgent
        from angelo_agent.antigravity_rpc import AcpConnection
        connection = AcpConnection(FakeAgent(Credentials(), {"HOME": "/h"}),
                                   on_request=lambda method, params: ("result", {"outcome": {"outcome": "cancelled"}}))
        ask_line = b'{"jsonrpc": "2.0", "id": 5, "method": "session/request_permission", "params": {}}'
        self.assertIn("both a request and a response", connection._dispatch(
            b'{"jsonrpc": "2.0", "id": 5, "method": "session/request_permission", "params": {}, "result": {}}'))
        self.assertIn("non-JSON constant", connection._dispatch(
            b'{"jsonrpc": "2.0", "id": 6, "method": "session/request_permission", "params": {"x": NaN}}'))
        self.assertIn("non-JSON constant", connection._dispatch(
            b'{"jsonrpc": "2.0", "id": 7, "method": "session/request_permission", "params": {"x": 1e999}}'))
        self.assertIsNone(connection._dispatch(ask_line))   # Queued; the writer isn't running, so not yet written.
        self.assertIn("reusing the id", connection._dispatch(ask_line))

    def test_an_approval_that_expired_before_its_write_is_written_as_a_cancellation(self):
        import host_waits
        from fake_acp_agent import Credentials, FakeAgent
        from angelo_agent.antigravity_rpc import AcpConnection
        fake = FakeAgent(Credentials(), {"HOME": "/h"})
        connection = AcpConnection(fake).start()
        self.addCleanup(connection.close)
        connection._queue({"jsonrpc": "2.0", "id": 77, "result": {"outcome": {"outcome": "selected",
                                                                             "optionId": "allow"}}},
                          recheck=lambda: False)
        host_waits.until(lambda: 77 in fake.client_answers, what="the written answer")
        self.assertEqual(fake.client_answers[77]["result"], {"outcome": {"outcome": "cancelled"}})

    def test_a_tools_list_request_without_a_usable_id_gets_no_list(self):
        from angelo_agent.antigravity_mcp import ToolServer
        server = ToolServer("angelo", tools=lambda: [{"name": "angelo_create_cube"}], calls=lambda *args: None)
        answer = server.message({"jsonrpc": "2.0", "id": None, "method": "tools/list"})
        self.assertIn("error", answer)
        self.assertNotIn("result", answer)


class ThreatModelB(unittest.TestCase):
    """Coordinator ruling (B), 2026-12-01: an honest Antigravity CLI, a hostile model. Approval rests only on fields
    the CLI itself sets (its structured name, kind and call id); model-influenced text (a title, argument values) may
    only add refusals."""

    def test_only_cli_set_fields_can_allow_and_text_only_refuses(self):
        cli_set = call(title=...)   # Structured name, kind, call id: nothing the model writes.
        self.assertEqual(ask(watch(), cli_set), ALLOW)
        for name, text in {"a matching title": "Run mcp_angelo_angelo_create_cube",
                           "arguments of any value": None}.items():
            with self.subTest(name):
                fields = {"title": text} if text else {"rawInput": {"name": "anything", "size": 10 ** 9},
                                                       "args": {"x": "y"}}
                self.assertEqual(ask(watch(), dict(call(title=...), **fields)), ALLOW)   # Same CLI fields: same answer.
        for title in ("Run mcp_angelo_angelo_inspect_scene", "browser", "rm -rf /"):
            with self.subTest(title=title):   # Text can only refuse.
                self.assertEqual(ask(watch(), call(title=title)), REJECT)
        for tool_call in (call(name=..., title="Run mcp_angelo_angelo_create_cube"),   # Text never allows.
                          call(kind="execute", title="Run mcp_angelo_angelo_create_cube"),
                          dict(call(name=..., title=...), rawInput={"tool": "mcp_angelo_angelo_create_cube"})):
            with self.subTest(tool_call=tool_call):
                self.assertEqual(ask(watch(), tool_call), REJECT)

    def credited(self, served, reports, declared=None):
        violations = []
        boundary = session.Boundary(LISTED, "angelo", {"model": "gemini-4-carbon", "mode": "default"},
                                    on_violation=lambda reason, fields: violations.append(reason), declared=declared)
        boundary.served("angelo_create_cube", served)
        for update in reports:
            boundary.update(dict({"sessionUpdate": "tool_call_update", "toolCallId": "c1", "kind": "other",
                                  "name": "mcp_angelo_angelo_create_cube"}, **update))
        return not violations

    def test_every_argument_report_is_compared_even_when_rawinput_is_absent(self):
        from angelo_agent.antigravity_launch import _declared_arguments
        cube = {"location": [0, 0, 0], "name": "A", "size": 2}
        self.assertFalse(self.credited(cube, [{"status": "completed", "args": dict(cube, size=3)}],
                                       _declared_arguments))   # Only ``args``, and it differs.
        self.assertFalse(self.credited(cube, [{"status": "completed"}], _declared_arguments))   # No evidence at all.
        self.assertTrue(self.credited(cube, [{"status": "pending", "args": cube, "rawInput": cube},
                                             {"status": "completed"}], _declared_arguments))   # Status-only completion.
        self.assertFalse(self.credited(cube, [{"status": "completed", "rawInput": cube},
                                              {"status": "completed", "args": dict(cube, size=3)}],
                                       _declared_arguments))   # A later ``args`` change after credit.

    def test_retained_report_text_is_budgeted_per_call(self):
        """Titles are kept as their identifiers, never as text; an unreadable identifier or argument evidence past
        the per-call budget is a contradiction."""
        from angelo_agent import antigravity_boundary
        boundary = watch()
        long_text = "Run mcp_angelo_angelo_create_cube " + "x" * (antigravity_boundary.CALL_BYTES // 2)
        boundary.update({"sessionUpdate": "tool_call_update", "toolCallId": "c8", "title": long_text})
        self.assertEqual(boundary._calls["c8"]["titles"], {frozenset({"mcp_angelo_angelo_create_cube"})})
        self.assertEqual(ask(boundary, call(identity="c8")), ALLOW)   # Long prose costs nothing.
        boundary.update({"sessionUpdate": "tool_call_update", "toolCallId": "c9",
                         "title": "Run " + "a_" * antigravity_boundary.IDENTIFIER_LIMIT})
        self.assertEqual(ask(boundary, call(identity="c9")), REJECT)   # An identifier no tool has: unreadable.
        huge = {"code": "x" * (antigravity_boundary.CALL_BYTES + 1)}   # One value past its bound (r37 NIT 4).
        boundary.update({"sessionUpdate": "tool_call_update", "toolCallId": "c10", "rawInput": huge})
        self.assertTrue(boundary._calls["c10"].get("overflow"))
        self.assertLessEqual(boundary._retained, antigravity_boundary.SESSION_BYTES)

    def test_a_script_at_the_schema_target_runs_call_after_call(self):
        """r36 MUST-1: agy 1.5.21 reports a call's arguments twice at its start (args, rawInput) and again at its
        completion; a script within the schema's size ("Under 27000 characters"), run hundreds of times in one
        session, is allowed, credited every time, and the session's budget is given back as each call settles."""
        from angelo_agent.antigravity_launch import _declared_arguments
        violations = []
        tools = ["angelo_execute_python"]
        boundary = session.Boundary(tools, "angelo", {"model": "gemini-4-carbon", "mode": "default"},
                                    on_violation=lambda reason, fields: violations.append(reason),
                                    declared=_declared_arguments)
        script = {"code": "print('x')\n" * 2450}   # About 26,900 characters.
        self.assertLess(len(script["code"]), 27000)
        for index in range(400):
            identity, name = "py%d" % index, "mcp_angelo_angelo_execute_python"
            boundary.update({"sessionUpdate": "tool_call", "toolCallId": identity, "kind": "other",
                             "status": "pending", "name": name, "title": "Run " + name, "args": script,
                             "rawInput": script})
            self.assertEqual(ask(boundary, call(name=name, identity=identity, args=script, rawInput=script),
                                 roster=tools), ALLOW)
            boundary.served("angelo_execute_python", dict(script))
            boundary.update({"sessionUpdate": "tool_call_update", "toolCallId": identity, "status": "completed",
                             "rawInput": script})
        self.assertEqual(violations, [])
        self.assertEqual(boundary._retained, 0)

    def test_a_proving_tools_list_must_be_a_plain_request(self):
        from angelo_agent.antigravity_mcp import ToolServer
        server = ToolServer("angelo", tools=lambda: [{"name": "angelo_create_cube"}], calls=lambda *args: None)
        for message in ({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "result": {}},
                        {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "error": {"code": 1, "message": "x"}},
                        {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": "x"}):
            with self.subTest(message=message):
                self.assertIn("error", server.message(message))


def gemini_text():
    from angelo_agent import gemini_subscription
    return gemini_subscription


class LiveRecorder(unittest.TestCase):
    """r33 MUST 8: the live suite's recorder replaces ``Boundary.permission`` and must take what the provider passes
    (``params`` and the roster) and forward both, or the first real permission request ends the live run. The live
    suite imports bpy, so its recorder is read from its source and run on its own here."""

    def test_the_live_recorder_takes_and_forwards_the_roster(self):
        import ast
        path = Path(__file__).with_name("test_blender_gemini_subscription_live.py")
        source = path.read_text(encoding="utf-8")
        function = next(node for node in ast.parse(source).body
                        if isinstance(node, ast.FunctionDef) and node.name == "recorded_permission")
        forwarded, namespace = [], {"state": {}}

        def permission(boundary, params, roster=()):
            forwarded.append((params, roster))
            return ("result", {"outcome": {"outcome": "cancelled"}})
        namespace["_permission"] = permission
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"), namespace)
        params, roster = {"toolCall": call(), "options": OPTIONS}, frozenset({"angelo_create_cube"})
        self.assertEqual(namespace["recorded_permission"](watch(), params, roster),
                         ("result", {"outcome": {"outcome": "cancelled"}}))
        self.assertEqual(forwarded, [(params, roster)])
        self.assertEqual(namespace["state"]["permission_requests"][0]["roster"], 1)


if __name__ == "__main__":
    unittest.main()
