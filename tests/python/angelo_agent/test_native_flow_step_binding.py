# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Generation Flow step bills only the key and account the person approved (2.2.0 billing correctness).

A queued step resolves its provider key at submit time. If the person replaces the key of a connection while a run
waits on an earlier step, the later step would bill a different account under the same connection id. The run now
holds each approved step's binding scope (``GenerationBinding.scope_digest``: the key, or the team grant) and
``StudioFlowHost.start`` compares it with the binding it is about to submit with: a difference sends nothing, fails
that step with a clear message and starts nothing more.

The real ``flow_host.start_run``, ``FlowRun``, ``StudioFlowHost.start``, ``flow_graph`` and ``GenerationBinding`` run
here; ``bpy``, the AI Providers lookup (``ui.generation_binding``), the Studio agent, store and job workers are
stand-ins. No new API is used at import time, so the same file runs against an older build (the negative control).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import angelo_guard_twin  # noqa: E402,F401  C's authority, as the app's.

import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock

from test_native_flow_run_approval import _bpy_modules   # noqa: E402  (also puts scripts/addons_core on sys.path)
from test_native_flows import IMAGE_ACCOUNT, MESH_ACCOUNT, catalog, generated, hero_flow, library   # noqa: E402

MODULES = _bpy_modules()
with mock.patch.dict(sys.modules, MODULES):
    import angelo_agent   # noqa: E402
    from angelo_agent import flow_host   # noqa: E402
    from angelo_agent.flow_graph import LibraryIndex, evaluate, plan, request_for, select   # noqa: E402
    from angelo_agent.generative import GenerationBinding   # noqa: E402
    from angelo_agent import team_connections, team_errors   # noqa: E402,F401  (kept in LOADED for the team tests)
    LOADED = {name: module for name, module in sys.modules.items() if name.startswith("angelo_agent")}


def branches():
    """A step marked for review beside an independent chain: Pick (review) and Prep start together; After waits on
    Prep, so it reaches its submit after Pick is ready for its review."""
    from angelo_agent.flow_spec import normalize
    from test_native_flows import SKETCH
    fields = {"connection_id": IMAGE_ACCOUNT, "model": "image-model"}
    return normalize({"nodes": [
        {"id": "Sketch", "type": "IMAGE", "fields": {"source": {"kind": "ASSET", "id": SKETCH}}},
        {"id": "Pick", "type": "GENERATE_IMAGE", "fields": dict(fields, prompt="pick", variants=2)},
        {"id": "Prep", "type": "GENERATE_IMAGE", "fields": dict(fields, prompt="prep")},
        {"id": "After", "type": "GENERATE_IMAGE", "fields": dict(fields, prompt="after")},
        {"id": "Final", "type": "GENERATE_IMAGE", "fields": dict(fields, prompt="final")},   # After the pick.
    ], "links": [
        {"from": "Sketch", "to": "Pick", "input": "references"},
        {"from": "Sketch", "to": "Prep", "input": "references"},
        {"from": "Prep", "to": "After", "input": "references"},
        {"from": "Pick", "to": "Final", "input": "references"},
    ]})


def personal(connection, key):
    return GenerationBinding(connection, "fal_api", ("image-model", "mesh-model"), True, key)


class Fixture:
    """One provider key per connection, replaceable mid-run, and what was sent with which key."""

    def __init__(self, flow):
        self.flow, self.assets = flow, library()
        self.keys = {IMAGE_ACCOUNT: personal(IMAGE_ACCOUNT, "image-key-1"),
                     MESH_ACCOUNT: personal(MESH_ACCOUNT, "mesh-key-1")}
        self.submitted = []   # (node, scope digest sent with)
        self.checking = set()   # Connections whose (unchanged) key is being checked again: no binding meanwhile.

    def binding(self, connection_id):
        if connection_id not in self.keys or connection_id in self.checking:
            raise ValueError("The generation connection is unavailable; open AI Providers")
        return self.keys[connection_id]

    def scope_digest(self, connection_id):
        """connection_access.scope_digest: the key on the connection, whatever its check is doing."""
        return self.keys[connection_id].scope_digest() if connection_id in self.keys else None

    def finish(self):
        for asset in self.assets.values():
            if asset["status"] == "generating":
                asset.update(status="ready", files=["out.png"])

    def modules(self):
        """Stand-ins for what ``StudioFlowHost.start`` imports: AI Providers, the Studio agent and its price helpers."""
        fixture = self

        class Agent:
            def __init__(self, store, workers, catalog_fn, binding, *rest):
                self.binding = binding

            def generation(self, args):
                connection = args["connection_id"]
                return ({"name": "Model", "connection": connection, "mode": "fal_api", "id": args["model"]},
                        self.binding(connection), args["options"], [])

        ui = types.ModuleType("angelo_agent.ui")
        ui.generation_binding = fixture.binding
        access = types.ModuleType("angelo_agent.connection_access")
        access.scope_digest = fixture.scope_digest
        studio_agent = types.ModuleType("angelo_agent.studio_agent")
        studio_agent.StudioAgent = Agent
        studio_agent.StudioPending = type("StudioPending", (), {})   # flow_tools' base for a pending run's result.
        video = types.ModuleType("angelo_agent.studio_agent_video")
        video.reference_list, video.video_price = (lambda refs: []), (lambda *args: None)
        model = types.ModuleType("angelo_agent.studio_agent_3d")
        model.model_price = lambda *args: None
        return {"angelo_agent.ui": ui, "angelo_agent.connection_access": access, "angelo_agent.studio_agent": studio_agent,
                "angelo_agent.studio_agent_video": video, "angelo_agent.studio_agent_3d": model}

    def store(self):
        fixture = self

        class Store:
            folders = {}

            def folder(self, name):
                return {"id": "flow-folder"}

            def add(self, kind, prompt, name, connection, folder, **fields):
                lineage = fields["lineage"]
                identity = generated(fixture.assets, lineage["key"], lineage["variant"], status="generating",
                                     node=lineage["node"])
                return dict(fixture.assets[identity], lineage=lineage)

            def update(self, record):
                fixture.assets[record["id"]].update(record)

        return Store()

    def workers(self):
        fixture = self

        class Workers:
            closed, active = False, []

            def start(self, asset, binding, options, refs):
                fixture.submitted.append((asset["lineage"]["node"], binding.scope_digest()))

        return Workers()

    def host_class(self):
        fixture = self
        base = flow_host.StudioFlowHost

        class Host(base):
            """The real ``start``; the library and the flow are in memory."""

            def tree(self):
                return SimpleNamespace(name=self.tree_name)

            def states(self):
                return evaluate(fixture.flow, LibraryIndex(fixture.assets), catalog=catalog)

            def request(self, line):
                return request_for(fixture.flow, self.states(), line["node"])

            def next_variant(self, key):
                return len(LibraryIndex(fixture.assets).by_key.get(key, []))

            def asset(self, identity):
                return fixture.assets.get(identity)

            def capacity(self):
                return 4 - sum(1 for a in fixture.assets.values() if a["status"] == "generating")

            def chosen(self, node, key):
                return self.states()[node]["chosen"]

            def stop(self, identity, person=True):
                pass

        return Host


class FlowStepBindingTests(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture(hero_flow(variants=1, review=False))   # Sheet → Turnaround (image) → Mesh (3D)
        stand_ins = self.fixture.modules()
        self.patches = [mock.patch.dict(sys.modules, {**MODULES, **LOADED, **stand_ins})]
        for name, module in stand_ins.items():
            self.patches.append(mock.patch.object(angelo_agent, name.rsplit(".", 1)[1], module, create=True))
        self.patches += [mock.patch.object(flow_host, "StudioFlowHost", self.fixture.host_class()),
                         mock.patch.object(flow_host, "library", self.fixture.store),
                         mock.patch.object(flow_host, "jobs", self.fixture.workers),
                         mock.patch.object(flow_host.flow_tree, "flow_id", lambda tree: "flow-id")]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()

    def start(self):
        """The person approves the whole run (the Run button: the start is the approval) and it starts."""
        run_plan = plan(self.fixture.flow, evaluate(self.fixture.flow, LibraryIndex(self.fixture.assets), catalog=catalog))
        selection = select(run_plan, self.fixture.flow)
        self.assertEqual([line["node"] for line in selection["now"]], ["Sheet", "Turnaround", "Mesh"])
        return flow_host.start_run(SimpleNamespace(name="Hero"), selection, owner="test")

    def advance(self, run):
        """Jobs finish, then a pump tick: the run advances and its outcome is recorded on the flow (flow_host.pump)."""
        self.fixture.finish()
        run.tick()
        flow_host._after_tick(run)

    def test_an_unchanged_key_runs_every_step(self):
        run = self.start()
        self.advance(run)
        self.advance(run)
        self.advance(run)
        self.assertEqual([node for node, _ in self.fixture.submitted], ["Sheet", "Turnaround", "Mesh"])
        self.assertEqual(run.result()["status"], "DONE")

    def test_a_key_replaced_mid_run_sends_nothing_more(self):
        run = self.start()
        self.assertEqual([node for node, _ in self.fixture.submitted], ["Sheet"])
        approved = self.fixture.submitted[0][1]
        # The person replaces the image connection's key (another account) while Sheet generates.
        self.fixture.keys[IMAGE_ACCOUNT] = personal(IMAGE_ACCOUNT, "image-key-of-another-account")
        self.advance(run)
        self.assertEqual([node for node, _ in self.fixture.submitted], ["Sheet"],
                         "Turnaround would bill the replaced key's account under the same connection id")
        self.assertTrue(all(scope == approved for _, scope in self.fixture.submitted))
        steps = {step["node"]: step for step in run.result()["steps"]}
        self.assertEqual(steps["Turnaround"]["state"], "FAILED")
        self.assertEqual(steps["Turnaround"]["error"], getattr(flow_host, "BINDING_REFUSED", "<no message>"))
        self.assertEqual(run.result().get("stopped_because"), steps["Turnaround"]["error"])
        binding = getattr(flow_host, "flow_binding", None)   # The latest run's refusal, as flow_host.refusal reads it.
        self.assertEqual(binding.refused("flow-id") if binding else "",
                         steps["Turnaround"]["error"], "the flow editor shows why its latest run stopped")
        self.assertEqual(steps["Mesh"]["state"], "STOPPED", "nothing more starts after the refusal")
        self.assertEqual(run.result()["status"], "STOPPED")
        self.advance(run)
        self.assertEqual(len(self.fixture.submitted), 1)

    def test_another_connection_replaced_stops_only_at_its_step(self):
        run = self.start()
        self.fixture.keys[MESH_ACCOUNT] = personal(MESH_ACCOUNT, "mesh-key-of-another-account")
        self.advance(run)
        self.advance(run)
        self.assertEqual([node for node, _ in self.fixture.submitted], ["Sheet", "Turnaround"])
        steps = {step["node"]: step for step in run.result()["steps"]}
        self.assertEqual(steps["Mesh"]["state"], "FAILED")
        self.assertEqual(steps["Turnaround"]["state"], "DONE")

    @staticmethod
    def team(scope, token):
        tokens = SimpleNamespace(access_token=lambda stale="": token, redact=lambda text: text)
        return GenerationBinding(IMAGE_ACCOUNT, "fal_team", ("image-model",), True, "", "https://gateway", tokens, scope)

    def test_a_team_token_renewal_proceeds(self):
        self.fixture.keys[IMAGE_ACCOUNT] = self.team("org-1/person-1", "token-1")
        run = self.start()
        self.fixture.keys[IMAGE_ACCOUNT] = self.team("org-1/person-1", "token-2")   # Renewed: the same grant.
        self.advance(run)
        self.assertEqual([node for node, _ in self.fixture.submitted], ["Sheet", "Turnaround"])

    def test_another_team_grant_stops(self):
        self.fixture.keys[IMAGE_ACCOUNT] = self.team("org-1/person-1", "token-1")
        run = self.start()
        self.fixture.keys[IMAGE_ACCOUNT] = self.team("org-2/person-1", "token-1")   # Another organization's grant.
        self.advance(run)
        self.assertEqual([node for node, _ in self.fixture.submitted], ["Sheet"])
        self.assertEqual({s["node"]: s["state"] for s in run.result()["steps"]}["Turnaround"], "FAILED")

    def test_a_connection_without_a_binding_at_approval_never_submits(self):
        del self.fixture.keys[MESH_ACCOUNT]   # Not connected when the person approves (the step fails at its turn).
        run = self.start()
        self.fixture.keys[MESH_ACCOUNT] = personal(MESH_ACCOUNT, "mesh-key-connected-later")
        self.advance(run)
        self.advance(run)
        self.assertEqual([node for node, _ in self.fixture.submitted], ["Sheet", "Turnaround"],
                         "a key connected after approval is not the approved one")

    def test_a_replacement_key_still_being_checked_stops_the_run(self):
        """A key being verified (or a removed connection) binds nothing: the run stops at that step as for another key,
        before the step's catalog readiness could fail it alone and let later steps start."""
        run = self.start()
        self.fixture.keys.pop(IMAGE_ACCOUNT)   # ui.generation_binding raises while the new key is checked.
        self.advance(run)
        self.assertEqual([node for node, _ in self.fixture.submitted], ["Sheet"])
        steps = {step["node"]: step for step in run.result()["steps"]}
        self.assertEqual((steps["Turnaround"]["state"], steps["Mesh"]["state"]), ("FAILED", "STOPPED"))
        self.assertEqual(run.result()["status"], "STOPPED")

    def test_a_refusal_outranks_a_review_stop(self):
        """One branch finishes a step marked for review while another branch is refused: the refusal is the outcome
        (no pick prompt, no instructions to continue), and the reviewed outputs are kept."""
        self.fixture.flow = branches()
        run_plan = plan(self.fixture.flow, evaluate(self.fixture.flow, LibraryIndex(self.fixture.assets), catalog=catalog))
        selection = select(run_plan, self.fixture.flow)
        run = flow_host.start_run(SimpleNamespace(name="Hero"), selection, owner="test")
        self.assertEqual(selection["later"] and [line["node"] for line in selection["later"]], ["Final"])
        self.assertEqual({node for node, _ in self.fixture.submitted}, {"Pick", "Prep"})
        self.fixture.keys[IMAGE_ACCOUNT] = personal(IMAGE_ACCOUNT, "image-key-of-another-account")
        self.advance(run)
        result = run.result()
        steps = {step["node"]: step for step in result["steps"]}
        self.assertEqual(steps["Pick"]["state"], "DONE")
        self.assertEqual(steps["After"]["state"], "FAILED")
        self.assertNotIn("review_stop", result)
        self.assertEqual(result["status"], "STOPPED")

    def test_a_connection_lost_after_the_check_is_still_a_refusal(self):
        """The connection goes away between the pre-check and the request (the catalog then refuses the step): the
        failure is classified by checking the binding again, so the run stops instead of starting other steps."""
        run = self.start()
        host = run.host
        real = type(host).request

        def request(this, line):
            if line["node"] == "Turnaround":
                self.fixture.keys.pop(IMAGE_ACCOUNT)
                raise ValueError("its account or model isn't in the catalog")
            return real(this, line)
        with mock.patch.object(type(host), "request", request):
            self.advance(run)
        self.assertEqual([node for node, _ in self.fixture.submitted], ["Sheet"])
        steps = {step["node"]: step for step in run.result()["steps"]}
        self.assertEqual((steps["Turnaround"]["state"], steps["Mesh"]["state"]), ("FAILED", "STOPPED"))
        self.assertTrue(run.result().get("stopped_because"))

    def test_a_job_refused_on_its_way_stops_queued_steps_at_once(self):
        """One variant's request is refused on its way (its team owner changed: ``refused`` on its record) while its
        sibling still generates: the run stops then, so a queued independent step never takes the freed place."""
        self.fixture.flow = branches()
        run_plan = plan(self.fixture.flow, evaluate(self.fixture.flow, LibraryIndex(self.fixture.assets), catalog=catalog))
        run = flow_host.start_run(SimpleNamespace(name="Hero"), select(run_plan, self.fixture.flow), owner="test")
        first, second = run.steps["Pick"]["assets"]
        self.fixture.assets[first].update(status="failed", error="refused on its way", refused=True)
        self.fixture.assets[next(a for a in run.steps["Prep"]["assets"])].update(status="ready", files=["p.png"])
        run.tick()
        flow_host._after_tick(run)
        result = run.result()
        steps = {step["node"]: step for step in result["steps"]}
        self.assertEqual(steps["Pick"]["state"], "FAILED")
        self.assertEqual(steps["After"]["state"], "STOPPED", "nothing more starts once a refusal is known")
        self.assertEqual(self.fixture.assets[second]["status"], "generating", "its sibling goes on")
        self.assertEqual(result.get("stopped_because"), getattr(flow_host, "BINDING_REFUSED", "<none>"))
        self.assertNotIn("After", [node for node, _ in self.fixture.submitted])

    def test_an_unchanged_key_checked_again_is_no_refusal(self):
        """The approved key is being checked again (no binding meanwhile): the step fails as it always did, its
        independent branch goes on, and the run is not stopped as for another key."""
        self.fixture.flow = branches()
        run_plan = plan(self.fixture.flow, evaluate(self.fixture.flow, LibraryIndex(self.fixture.assets), catalog=catalog))
        run = flow_host.start_run(SimpleNamespace(name="Hero"), select(run_plan, self.fixture.flow), owner="test")
        self.fixture.checking.add(IMAGE_ACCOUNT)
        for identity in run.steps["Prep"]["assets"]:
            self.fixture.assets[identity].update(status="ready", files=["p.png"])
        run.tick()
        steps = {step["node"]: step for step in run.result()["steps"]}
        self.assertEqual(steps["After"]["state"], "FAILED", "it could not bind: an ordinary failure")
        self.assertNotIn("stopped_because", run.result())

    def test_the_agent_card_is_another_approval_after_a_key_is_replaced(self):
        """The chat's card (``FlowReview``) holds the scopes it was made with; a key replaced before the person
        approves makes the re-check differ (as the Studio precondition), and the run checks each submit too."""
        from angelo_agent.flow_tools import FlowReview
        run_plan = plan(self.fixture.flow, evaluate(self.fixture.flow, LibraryIndex(self.fixture.assets), catalog=catalog))
        lines = [line for line in run_plan["lines"] if line["action"] == "GENERATE"]
        before = FlowReview("Hero", self.fixture.flow, run_plan, flow_host.binding_scopes(lines))
        same = FlowReview("Hero", self.fixture.flow, run_plan, flow_host.binding_scopes(lines))
        self.fixture.keys[IMAGE_ACCOUNT] = personal(IMAGE_ACCOUNT, "image-key-of-another-account")
        after = FlowReview("Hero", self.fixture.flow, run_plan, flow_host.binding_scopes(lines))
        self.assertEqual(before, same)
        self.assertNotEqual(before, after)



class ScopeDigestTests(unittest.TestCase):
    """connection_access.scope_digest itself: a personal key's identity, and nothing for a key no request could send
    (it never raises, so a flow tool's precondition taking the scopes never fails uncoded)."""

    def digest(self, key):
        record = {"id": "conn", "mode": "OPENAI"}
        ui = SimpleNamespace(_memory_keys={"conn": key} if key is not None else {})
        with mock.patch.dict(sys.modules, {**MODULES, **LOADED}):
            from angelo_agent import connection_access
        with mock.patch.dict(sys.modules, {**MODULES, **LOADED}), \
                mock.patch.object(connection_access, "find_connection", lambda connection_id: record), \
                mock.patch.object(connection_access, "_ui", lambda: ui), \
                mock.patch.object(connection_access, "is_team", lambda mode: False):
            return connection_access.scope_digest("conn")

    def test_a_key_is_its_digest_and_another_key_differs(self):
        self.assertEqual(len(self.digest("sk-one")), 64)
        self.assertNotEqual(self.digest("sk-one"), self.digest("sk-two"))

    def test_a_key_no_request_could_send_binds_nothing(self):
        for key in (None, "", "  ", "sk with space", "sk-\x01"):
            with self.subTest(key=key):
                self.assertIsNone(self.digest(key))


class TeamOwnerTests(unittest.TestCase):
    """A team binding's token is only ever one of the account it was approved for (generative.request_headers ->
    team_account_refresh.access_token's ``owner``): a switch to another organization or person sends nothing."""

    def account(self, org="org-1", user="person-1"):
        with mock.patch.dict(sys.modules, {**MODULES, **LOADED}):
            from angelo_agent.team_account_refresh import RefreshTasks
            from angelo_agent.team_view import SIGNED_IN
        import threading

        class Account(RefreshTasks):
            console_url = "https://console"

            def __init__(self):
                self._lock, self._refresh_lock = threading.RLock(), threading.Lock()
                self._view = SimpleNamespace(status=SIGNED_IN, org_id=org, user_id=user)
                self._access, self._access_expiry, self._epoch = "token-1", 10_000.0, 1
                self._sid = "sign-in-1"

            def _monotonic(self):
                return 0.0

            def _ended_elsewhere(self, epoch, sid):   # Its sign-in ended in no other window.
                return None

            def _refresh(self, epoch, stale=""):
                self._access, self._access_expiry = "token-2", 10_000.0

        return Account()

    def test_a_token_only_for_its_owner(self):
        TeamError = LOADED["angelo_agent.team_errors"].TeamError if "angelo_agent.team_errors" in LOADED else None
        if TeamError is None:
            with mock.patch.dict(sys.modules, {**MODULES, **LOADED}):
                from angelo_agent.team_errors import TeamError
        account = self.account()
        approved = getattr(account, "owner_scope", lambda: "https://console|org-1|person-1")()
        binding = GenerationBinding(IMAGE_ACCOUNT, "fal_team", ("image-model",), True, "", "https://gateway", account,
                                    approved)
        self.assertEqual(binding.request_headers(), {"Authorization": "Bearer token-1"})
        self.assertEqual(binding.request_headers({"Authorization": "Bearer token-1"}),
                         {"Authorization": "Bearer token-2"}, "a renewal for the same owner proceeds")
        account._view = SimpleNamespace(status=account._view.status, org_id="org-2", user_id="person-1")
        with self.assertRaises(TeamError):
            binding.request_headers()   # Signed in to another organization meanwhile: no token, nothing sent.
        with self.assertRaises(TeamError):
            binding.request_headers({"Authorization": "Bearer token-2"})   # Nor after a renewal.

    def test_a_switch_during_a_renewal_hands_out_no_token(self):
        TeamError = LOADED["angelo_agent.team_errors"].TeamError
        account = self.account()
        approved = account.owner_scope()

        def renew_into_another_organization(epoch, stale=""):
            account._view = SimpleNamespace(status=account._view.status, org_id="org-2", user_id="person-1")
            account._access, account._access_expiry = "token-of-org-2", 10_000.0
        account._refresh = renew_into_another_organization
        with self.assertRaises(TeamError):
            account.access_token(stale="token-1", owner=approved)

    def test_an_owner_change_reaches_the_job_as_a_refusal(self):
        """The request's token is refused for another owner: the job's error is ``BindingRefused``, which the worker
        records as ``refused`` (studio_generation), not an ordinary failure."""
        with mock.patch.dict(sys.modules, {**MODULES, **LOADED}):
            from angelo_agent import studio_http
        errors = LOADED["angelo_agent.team_errors"]
        Text = LOADED["angelo_agent.display_text"].Text

        class Tokens:
            def access_token(self, stale="", owner=None):
                raise errors.OwnerChanged(Text(errors.OTHER_ACCOUNT))
        binding = GenerationBinding(IMAGE_ACCOUNT, "fal_team", ("image-model",), True, "", "https://gateway", Tokens(),
                                    "https://console|org-1|person-1")
        with self.assertRaises(studio_http.BindingRefused):
            studio_http._headers(binding)

    def test_a_record_of_another_owner_binds_nothing(self):
        """A team connection record shown for the previous account (before the pump refreshed the records) never
        binds to the signed-in one's scope."""
        connections = LOADED["angelo_agent.team_connections"]
        view = SimpleNamespace(org_id="org-2", user_id="person-1")
        mine = {"id": connections.connection_id("https://console", "org-2", "person-1", "fal_team"), "mode": "fal_team"}
        stale = {"id": connections.connection_id("https://console", "org-1", "person-1", "fal_team"), "mode": "fal_team"}
        self.assertEqual(connections.bound_scope(view, "https://console", mine), "https://console|org-2|person-1")
        with self.assertRaises(ValueError):
            connections.bound_scope(view, "https://console", stale)


if __name__ == "__main__":
    unittest.main()
