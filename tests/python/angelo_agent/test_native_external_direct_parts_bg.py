# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2.4.0 direct typed tools, parallel external-subagent parts, and zero-UI background file mode.

Exercises real ``ExternalHost``, ``LocalCliServer``, ``external_mcp.Server``, ``cli_client``,
``WorkerDirectClient``, ``PartChannels``, and ``external_background`` without launching Blender.
"""

import suite_isolation  # noqa: F401
from host_waits import CAP_S  # noqa: E402

import base64
import io
import json
import math
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import angelo_guard_twin  # noqa: E402
from angelo_agent import app_policy, cli_client, context_folder_host, external_background, external_direct  # noqa: E402
from angelo_agent import external_mcp_tools, external_parts, external_places, grant_authority, managed_policy  # noqa: E402
from angelo_agent import parallel_access, worker_refusals  # noqa: E402
from angelo_agent.controller import ToolDispatchBudget  # noqa: E402
from angelo_agent.external_clients import AppRegistry  # noqa: E402
from angelo_agent.external_host import ClientRegistry, ExternalHost  # noqa: E402
from angelo_agent.external_mcp import Server  # noqa: E402
from angelo_agent.managed_policy import Policy  # noqa: E402
from angelo_agent.worker_direct_client import WorkerDirectClient  # noqa: E402
from angelo_agent.worker_script import SCRIPT  # noqa: E402
from test_native_external_mcp import AppEnvironment, LISTENER, PNG, TurnProvider  # noqa: E402

HANDLE_A = "scn:" + "a" * 32 + ":101"
SCENE_HANDLE = "scn:" + "a" * 32 + ":1"
REV_A = "1" * 64
SCENE_REV = "2" * 64


class RichExecutor:
    """Fake BlenderExecutor supporting scene queries with handles/revisions, cubes, and scripts."""
    native_job_tools = ()

    def __init__(self, state):
        self.state = state
        self.calls = []
        self.studio_context = None

    def precondition(self, name, arguments):
        return None

    def execute(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "angelo_inspect_scene":
            return {"mode": "OBJECT", "objects": [{"name": "Hero", "type": "MESH", "handle": HANDLE_A,
                                                   "object_revision": REV_A}]}
        if name == "angelo_scene_settings":
            return {"handle": SCENE_HANDLE, "name": "Scene", "revision": SCENE_REV, "values": {}}
        if name == "angelo_scene_object":
            return {"object": arguments.get("object"), "name": "Hero", "object_revision": REV_A,
                    "revision_exact": True, "program_revision_supported": True, "revision_limitations": []}
        if name == "angelo_create_cube":
            return {"success": True, "scene_changed": True, "object": arguments.get("name", "Cube")}
        if name == "angelo_execute_python":
            return {"success": True, "scene_changed": True, "result": 42}
        return {"success": True, "tool": name}


class FakeWorkerProcess:
    """Thread-safe stand-in for ``worker_process.WorkerProcess`` simulating an isolated --background Blender.
    Emits real ``live_layout.layout`` keys (``size``, ``bounds``, ``collections``, ``objects``)."""

    def __init__(self, part, *, environ=None, barrier=None, start_gate=None, edit_gate=None,
                 save_error=None, vet_result=None, bounds=None, size=None, noisy_stdout=False):
        self.part = Path(part)
        self.environ = environ or {}
        self.barrier = barrier
        self.start_gate = start_gate
        self.edit_gate = edit_gate
        self.save_error = save_error
        self.vet_result = vet_result
        self.noisy_stdout = noisy_stdout
        self._alive = False
        self._stopped = threading.Event()
        self.calls = []
        self.saved = 0
        self.ready = {"layout": {
            "objects": ["PartMesh"],
            "collections": [],
            "size": size if size is not None else [1.0, 1.0, 2.0],
            "bounds": bounds if bounds is not None else [[-0.5, -0.5, -1.0], [0.5, 0.5, 1.0]],
            "revision": 0,
        }}

    def start(self):
        if self.start_gate is not None:
            self.start_gate.wait(timeout=CAP_S)
        self.part.parent.mkdir(parents=True, exist_ok=True)
        if not self.part.exists():
            self.part.write_bytes(b"BLENDER_FAKE_PART")
        self._alive = True
        if self.noisy_stdout:
            print("Angelo: noisy worker diagnostic line")
        return self.ready

    def alive(self):
        return self._alive

    def request(self, op, timeout=60.0, **fields):
        if not self._alive:
            from angelo_agent.worker_process import WorkerUnavailable
            raise WorkerUnavailable("worker stopped")
        self.calls.append((op, fields))
        if op == "vet_source":
            if self.vet_result is not None:
                return dict(self.vet_result)
            return {"ok": True, "scripted_drivers": [], "auto_texts": [], "relative_paths": []}
        if op == "save":
            if self.save_error:
                return {"error": {"type": "RuntimeError", "code": "IO", "message": self.save_error}}
            self.saved += 1
            layout = dict(self.ready["layout"], revision=self.saved)
            return {"value": str(self.part), "layout": layout, "revision": self.saved}
        if op == "layout":
            return {"layout": dict(self.ready["layout"], revision=self.saved)}
        if op == "host_program":
            return {"value": fields.get("arguments"), "used": []}
        if op == "precondition":
            return {"value": ("pre", fields.get("name"))}
        if op == "execute":
            name = fields.get("name")
            if self.edit_gate is not None and name == "angelo_create_cube":
                # Wait until either gate opens or worker is stopped (preemption test).
                deadline = time.monotonic() + CAP_S
                while not self.edit_gate.is_set() and not self._stopped.is_set() and time.monotonic() < deadline:
                    time.sleep(0.01)
                if self._stopped.is_set():
                    from angelo_agent.worker_process import WorkerUnavailable
                    raise WorkerUnavailable("worker stopped")
            if self.barrier is not None and name == "angelo_create_cube":
                self.barrier.wait(timeout=CAP_S)
            if name == "angelo_inspect_scene":
                return {"result": {"mode": "OBJECT", "objects": [{"name": "PartMesh", "type": "MESH",
                                                                  "handle": HANDLE_A, "object_revision": REV_A}]}}
            if name == "angelo_scene_object":
                return {"result": {"object": fields.get("arguments", {}).get("object"), "name": "PartMesh",
                                   "object_revision": REV_A, "revision_exact": True,
                                   "program_revision_supported": True, "revision_limitations": []}}
            if name == "angelo_view":
                return {"result": {"views": [{"id": "view-1", "view": "ISO", "kind": "image",
                                              "path": "/private/worker/view.png",
                                              "png_b64": base64.b64encode(PNG).decode("ascii")}]},
                        "gpu_verdict": [True, ""]}
            if name == "angelo_create_cube":
                self.saved += 1
                layout = dict(self.ready["layout"], revision=self.saved)
                return {"result": {"success": True, "scene_changed": True,
                                   "object": fields.get("arguments", {}).get("name", "Cube")},
                        "layout": layout, "revision": self.saved}
            return {"result": {"success": True, "tool": name}}
        raise ValueError(f"Unexpected op {op}")

    def stop(self):
        self._alive = False
        self._stopped.set()


@unittest.skipIf(sys.platform == "win32", LISTENER)
class DirectToolsAndPartsTests(unittest.TestCase):
    def setUp(self):
        angelo_guard_twin.strict_for(self)
        managed_policy.reset(Policy())
        self.addCleanup(managed_policy.reset)
        self.root = Path(tempfile.mkdtemp(prefix="sdcp-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = str(self.root / "state")
        self.env = AppEnvironment(self.state)
        self.env.attach = lambda controller, attachments: []
        _orig_deliver = self.env.deliver
        self.env.deliver = lambda controller, text, references=(): _orig_deliver(controller, text)
        self.merged_calls = []
        self.part_barrier = None
        self.part_limit_value = 4
        limit_patch = mock.patch.object(parallel_access, "worker_limit", side_effect=lambda: self.part_limit_value)
        limit_patch.start()
        self.addCleanup(limit_patch.stop)
        self.env.part_client_factory = lambda path: WorkerDirectClient(
            path, environ={}, worker_factory=lambda p, environ=None: FakeWorkerProcess(p, environ=environ,
                                                                                       barrier=self.part_barrier))
        self.env.merge_parts = self._fake_merge
        self.executor = RichExecutor(self.state)
        self.host = ExternalHost(self.env, environ={}, runtime_directory=self.root / "run")
        self.addCleanup(self.host.stop)
        self.addCleanup(lambda: [c.close() for c in self.env._controllers.values()])
        self.name = AppRegistry(self.state).connect("claude_code")
        self.approve = None
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        import angelo_agent
        console = types.SimpleNamespace(submit=self.env.submit)
        for patcher in (mock.patch.dict(sys.modules, {"angelo_agent.console": console}),
                        mock.patch.object(angelo_agent, "console", console, create=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _fake_merge(self, controller, validated, parts, name_of, layouts):
        self.merged_calls.append((validated, parts, {n: name_of(n) for n in parts}, layouts))
        return {"success": True, "scene_changed": True,
                "merged": [{"worker": p["worker"], "collection": name_of(p["worker"]), "objects": 1,
                            "placements": len(p["placements"])} for p in validated["parts"]]}

    def tick(self):
        self.host.pump()
        for controller in list(self.env._controllers.values()):
            controller.pump_events()
            controller.pump_tools(self.executor, self.env.document, budget=ToolDispatchBudget(seconds=60),
                                  apply_mutation=lambda call, c=controller: c.execute_tool(call, self.executor,
                                                                                            c.document))
            for call in list(controller.pending.values()):
                if call.approval and not call.executing and not call.automatic and self.approve is not None:
                    self.approve(controller, call)

    def call_mcp(self, tool, arguments=None, timeout=15):
        self.host.pump()
        out = io.StringIO()
        server = Server(self.name, self.state, stdout=out)
        server.dispatch({"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                         "params": {"name": tool, "arguments": arguments or {}}})
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            lines = [json.loads(line) for line in out.getvalue().splitlines() if line]
            answers = [line for line in lines if line.get("id") == 11]
            if answers:
                self.tick()
                return answers[0]["result"]
            self.tick()
            time.sleep(0.005)
        self.fail(f"no MCP answer for {tool}")

    def call_cli_wire(self, request, *, key=None, label=None, timeout=15):
        self.host.pump()
        box, done = {}, threading.Event()
        lbl = label or self.name
        k = AppRegistry(self.state).key(lbl) if key is None and lbl == self.name else key

        def worker():
            box["value"] = cli_client.run(request, self.state, lbl, 10, key=k)
            done.set()

        threading.Thread(target=worker, daemon=True).start()
        deadline = time.monotonic() + timeout
        while not done.is_set() and time.monotonic() < deadline:
            self.tick()
            time.sleep(0.005)
        self.assertTrue(done.is_set(), f"CLI wire call timed out: {request}")
        self.tick()
        return box["value"]

    def test_direct_read_short_handles_bounded_edit_and_idempotency(self):
        # 1. Read scene directly (zero LLM): returns short o1 handle.
        res = self.call_mcp("angelo_inspect_scene", {})
        self.assertFalse(res["isError"], res)
        sc = res["structuredContent"]
        self.assertEqual(sc["objects"][0]["handle"], "o1")

        # 2. Follow-up scene_object expands o1 back to full HANDLE_A before executor runs.
        res2 = self.call_mcp("angelo_scene_object", {"object": "o1"})
        self.assertFalse(res2["isError"], res2)
        self.assertEqual(self.executor.calls[-1][0], "angelo_scene_object")
        self.assertEqual(self.executor.calls[-1][1]["object"], HANDLE_A)

        # 3. Bounded typed edit auto-runs in AUTO_BOUNDED without a card.
        edit = self.call_mcp("angelo_create_cube", {"name": "Pillar", "size": 2.0, "location": [0.0, 0.0, 0.0]})
        self.assertFalse(edit["isError"], edit)
        self.assertEqual(edit["structuredContent"]["object"], "Pillar")

        # 4. Invalid arguments return exact_schema so the external agent fixes in one round-trip.
        bad = self.call_mcp("angelo_create_cube", {"size": "not-a-number"})
        self.assertTrue(bad["isError"])
        self.assertIn("exact_schema", bad["structuredContent"])

        # 5. Idempotent replay on same call_id executes once; different args on same id fail invalid.
        before = len(self.executor.calls)
        once_args = {"name": "Once", "size": 1.0, "location": [0.0, 0.0, 0.0]}
        other_args = {"name": "Other", "size": 1.0, "location": [0.0, 0.0, 0.0]}
        first = self.call_cli_wire({"command": "call", "args": {"tool": "angelo_create_cube",
                                                                "arguments": once_args, "id": "idem-1", "wait": 5}})
        second = self.call_cli_wire({"command": "call", "args": {"tool": "angelo_create_cube",
                                                                 "arguments": once_args, "id": "idem-1", "wait": 5}})
        conflict = self.call_cli_wire({"command": "call", "args": {"tool": "angelo_create_cube",
                                                                   "arguments": other_args, "id": "idem-1", "wait": 5}})
        self.assertEqual(first["code"], "ok")
        self.assertEqual(second["code"], "ok")
        self.assertEqual(len(self.executor.calls), before + 1)
        self.assertEqual(conflict["code"], "invalid")

    def test_document_switch_refuses_edit_until_read_and_inherits_context_folders(self):
        self.call_mcp("angelo_inspect_scene", {})
        old_id = ClientRegistry(self.state).load()[self.name]
        folder = self.root / "game-project"
        folder.mkdir()
        angelo_guard_twin.harness(context_folder_host.grants(self.state).attach, old_id, folder)

        # Simulate opening a different .blend file.
        self.env.document = ("doc-b", 2)
        self.env._controllers[old_id].set_document(self.env.document)

        # Mutating direct edit MUST refuse with stale before inspecting the new document.
        stale = self.call_mcp("angelo_create_cube", {"name": "WrongDoc", "size": 1.0, "location": [0.0, 0.0, 0.0]})
        self.assertTrue(stale["isError"])
        self.assertEqual(stale["structuredContent"]["code"], "stale")

        # Direct read auto-rotates to a new conversation, reports moved=True, and inherits context folder read-only.
        read = self.call_mcp("angelo_inspect_scene", {})
        self.assertFalse(read["isError"], read)
        self.assertTrue(read["structuredContent"].get("moved"))
        new_id = ClientRegistry(self.state).load()[self.name]
        self.assertNotEqual(new_id, old_id)
        inherited = context_folder_host.grants(self.state).records(new_id)
        self.assertEqual(len(inherited), 1)
        self.assertEqual(inherited[0]["path"].name, "game-project")
        self.assertFalse(inherited[0]["working"])

        # After reading the new scene, edits succeed.
        ok = self.call_mcp("angelo_create_cube", {"name": "RightDoc", "size": 1.0, "location": [0.0, 0.0, 0.0]})
        self.assertFalse(ok["isError"], ok)

    def test_mutual_exclusion_and_look_only_policy(self):
        # Look-only org policy allows direct reads & part listing, refuses direct edits & part open.
        managed_policy.reset(Policy(allow_external_app_steering=False))
        self.host.pump()
        self.assertFalse(self.call_mcp("angelo_inspect_scene", {})["isError"])
        self.assertFalse(self.call_mcp("angelo_part_list", {})["isError"])
        denied_edit = self.call_mcp("angelo_create_cube", {"name": "Blocked", "size": 1.0, "location": [0.0, 0.0, 0.0]})
        self.assertTrue(denied_edit["isError"])
        self.assertEqual(denied_edit["structuredContent"]["code"], app_policy.REASON)
        denied_part = self.call_mcp("angelo_part_open", {"name": "pillar"})
        self.assertTrue(denied_part["isError"])
        self.assertEqual(denied_part["structuredContent"]["code"], app_policy.REASON)

        # Restore steering and verify mutual exclusion while an agent turn is running.
        managed_policy.reset(Policy())
        self.host.pump()
        self.env.provider = TurnProvider(self.release, script=False)
        sent = self.call_mcp("angelo_send", {"message": "Work on scene"})
        self.assertFalse(sent["isError"], sent)
        busy = self.call_mcp("angelo_create_cube", {"name": "Collision", "size": 1.0, "location": [0.0, 0.0, 0.0]})
        self.assertTrue(busy["isError"])
        self.assertEqual(busy["structuredContent"]["code"], "busy")
        self.release.set()

    def test_parallel_parts_run_concurrently_and_merge_with_placements(self):
        # Open two parallel parts.
        p1 = self.call_mcp("angelo_part_open", {"name": "pillar"})
        p2 = self.call_mcp("angelo_part_open", {"name": "arch"})
        self.assertFalse(p1["isError"], p1)
        self.assertFalse(p2["isError"], p2)
        self.assertEqual(p1["structuredContent"]["part"], "p1")
        self.assertEqual(p2["structuredContent"]["part"], "p2")

        listed = self.call_mcp("angelo_part_list", {})
        self.assertEqual(len(listed["structuredContent"]["parts"]), 2)

        # True concurrency proof: a 2-party barrier ONLY releases if both p1 and p2 execute simultaneously!
        self.part_barrier = threading.Barrier(2)
        self.host.pump()
        key = AppRegistry(self.state).key(self.name)
        results = {}

        def edit_part(part_id, cube_name):
            results[part_id] = cli_client.run(
                {"command": "call", "args": {"tool": "angelo_create_cube",
                                             "arguments": {"name": cube_name, "size": 1.0, "location": [0.0, 0.0, 0.0]},
                                             "part": part_id, "id": f"par-{part_id}", "wait": 10}},
                self.state, self.name, 15, key=key,
            )

        t1 = threading.Thread(target=edit_part, args=("p1", "PillarMesh"))
        t2 = threading.Thread(target=edit_part, args=("p2", "ArchMesh"))
        t1.start()
        t2.start()
        deadline = time.monotonic() + CAP_S
        while (t1.is_alive() or t2.is_alive()) and time.monotonic() < deadline:
            self.tick()
            time.sleep(0.005)
        t1.join(timeout=CAP_S)
        t2.join(timeout=CAP_S)
        self.assertEqual(results["p1"]["code"], "ok", results)
        self.assertEqual(results["p2"]["code"], "ok", results)
        self.part_barrier = None

        # Views inside a part return native MCP image blocks with zero disk paths.
        view = self.call_mcp("angelo_view", {"views": ["ISO"], "part": "p1"})
        self.assertFalse(view["isError"], view)
        self.assertTrue(any(item.get("type") == "image" for item in view["content"]))
        self.assertNotIn("/private/worker", json.dumps(view))

        # Unreviewed Python is refused in parallel part workers.
        no_py = self.call_mcp("angelo_execute_python", {"description": "x", "code": "result=1", "part": "p1"})
        self.assertTrue(no_py["isError"])

        # Merge both parts with rotation_deg, scalar scale, and ground placement.
        merged = self.call_mcp("angelo_part_merge", {"parts": [
            {"part": "p1", "placements": [{"location": [2.0, 0.0, 0.0], "rotation_deg": [0, 0, 90],
                                           "scale": 2.0, "ground": 0.5}]},
            {"part": "p2"},
        ]})
        self.assertFalse(merged["isError"], merged)
        self.assertEqual(len(self.merged_calls), 1)
        p1_placement = self.merged_calls[0][0]["parts"][0]["placements"][0]
        self.assertAlmostEqual(p1_placement["rotation"][2], math.radians(90), places=5)
        self.assertEqual(p1_placement["scale"], [2.0, 2.0, 2.0])
        # bounds min_z=-1.0 * scale_z=2.0 -> offset +2.0 + ground 0.5 = 2.5
        self.assertAlmostEqual(p1_placement["location"][2], 2.5, places=5)

        # Second merge of p1 without again=true is refused; closing all cleans up.
        dup = self.call_mcp("angelo_part_merge", {"parts": [{"part": "p1"}]})
        self.assertTrue(dup["isError"])
        # In unattended auto-merge, again=true on an already-merged part is ALSO refused (requires human card).
        again_ref = self.call_mcp("angelo_part_merge", {"parts": [{"part": "p1", "again": True}]})
        self.assertTrue(again_ref["isError"])
        self.assertEqual(again_ref["structuredContent"]["code"], "refused")
        closed = self.call_mcp("angelo_part_close", {"part": "all"})
        self.assertFalse(closed["isError"], closed)
        self.assertEqual(self.call_mcp("angelo_part_list", {})["structuredContent"]["parts"], [])

    def test_part_call_idempotency_across_long_poll_retries(self):
        """Slow part open and slow part edit polled with the same call_id execute ONCE, never duplicating workers."""
        start_gate = threading.Event()
        edit_gate = threading.Event()
        spawned = []

        def make_worker(path, environ=None):
            w = FakeWorkerProcess(path, environ=environ, start_gate=start_gate, edit_gate=edit_gate)
            spawned.append(w)
            return w

        self.env.part_client_factory = lambda path: WorkerDirectClient(path, environ={}, worker_factory=make_worker)
        # First poll returns pending (wait=0.05 < blocked start_gate); second poll joins the SAME open!
        first = self.call_cli_wire({"command": "call", "args": {
            "tool": "angelo_part_open", "arguments": {"name": "tower"}, "id": "open-slow-1", "wait": 0.05}})
        self.assertEqual(first["code"], "pending", first)
        start_gate.set()
        second = self.call_cli_wire({"command": "call", "args": {
            "tool": "angelo_part_open", "arguments": {"name": "tower"}, "id": "open-slow-1", "wait": 5.0}})
        self.assertEqual(second["code"], "ok", second)
        self.assertEqual(len(spawned), 1, "long-poll retry must NEVER spawn a second worker")

        # Slow part edit polled with the same call_id runs ONCE.
        part_id = second["result"]["part"]
        p_first = self.call_cli_wire({"command": "call", "args": {
            "tool": "angelo_create_cube", "arguments": {"name": "OnlyOnce", "size": 1.0, "location": [0, 0, 0]},
            "part": part_id, "id": "edit-slow-1", "wait": 0.05}})
        self.assertEqual(p_first["code"], "pending", p_first)
        edit_gate.set()
        p_second = self.call_cli_wire({"command": "call", "args": {
            "tool": "angelo_create_cube", "arguments": {"name": "OnlyOnce", "size": 1.0, "location": [0, 0, 0]},
            "part": part_id, "id": "edit-slow-1", "wait": 5.0}})
        self.assertEqual(p_second["code"], "ok", p_second)
        exec_calls = [c for c in spawned[0].calls if c[0] == "execute" and c[1].get("name") == "angelo_create_cube"]
        self.assertEqual(len(exec_calls), 1, "long-poll retry on part edit must NEVER double-execute")

    def test_part_bounds_rotated_ground_malformed_placements_and_shared_limit(self):
        """Real live_layout size/bounds, exact 8-corner rotated ground math, malformed placement safety, shared limit."""
        # Asymmetric bounds: X [-0.5, 0.5], Y [-0.5, 0.5], Z [0.0, 2.0]; rotate +90 deg around X -> old Y=+0.5..Z=2 -> Z in [-0.5, +0.5]
        # Wait: Rx(+90): z' = y*sin(90) + z*cos(90) = y; with scale [1, 2, 1], y_scaled in [-1.0, 1.0], so min_z = -1.0!
        asym_bounds = [[-0.5, -0.5, 0.0], [0.5, 0.5, 2.0]]
        self.env.part_client_factory = lambda path: WorkerDirectClient(
            path, environ={},
            worker_factory=lambda p, environ=None: FakeWorkerProcess(p, environ=environ,
                                                                     size=[1.0, 1.0, 2.0], bounds=asym_bounds),
        )
        # Worker limit = 0 refuses opening parts.
        self.part_limit_value = 0
        disabled = self.call_mcp("angelo_part_open", {"name": "blocked"})
        self.assertTrue(disabled["isError"])
        self.assertEqual(disabled["structuredContent"]["code"], "refused")

        # Worker limit = 1 is shared across connected apps.
        self.part_limit_value = 1
        second_app = AppRegistry(self.state).connect("codex", "codex-app")
        self.host.pump()
        p1 = self.call_mcp("angelo_part_open", {"name": "beam"})
        self.assertFalse(p1["isError"], p1)
        listed = self.call_mcp("angelo_part_list", {})
        row = listed["structuredContent"]["parts"][0]
        self.assertEqual(row["size_m"], [1.0, 1.0, 2.0])
        self.assertEqual(row["bounds_m"], asym_bounds)

        other_key = AppRegistry(self.state).key(second_app)
        blocked_second = self.call_cli_wire(
            {"command": "call", "args": {"tool": "angelo_part_open", "arguments": {"name": "second"},
                                         "id": "shared-lim-1", "wait": 5}},
            key=other_key, label=second_app,
        )
        self.assertEqual(blocked_second["code"], "busy", blocked_second)

        # Malformed placement with null / bool / NaN returns invalid and does NOT crash ExternalHost.drain!
        bad_null = self.call_mcp("angelo_part_merge", {"parts": [
            {"part": row["part"], "placements": [{"location": [None, 0, 0]}]}]})
        self.assertTrue(bad_null["isError"])
        self.assertEqual(bad_null["structuredContent"]["code"], "invalid")
        bad_bool = self.call_mcp("angelo_part_merge", {"parts": [
            {"part": row["part"], "placements": [{"scale": [True, 1, 1]}]}]})
        self.assertTrue(bad_bool["isError"])
        self.assertEqual(bad_bool["structuredContent"]["code"], "invalid")
        # Listener is still alive and serves rotated ground placement accurately!
        ok_rot = self.call_mcp("angelo_part_merge", {"parts": [
            {"part": row["part"], "placements": [{"rotation_deg": [90, 0, 0], "scale": [1, 2, 1], "ground": 0.25}]}]})
        self.assertFalse(ok_rot["isError"], ok_rot)
        # Rx(+90) maps y_scaled in [-1.0, +1.0] to z' in [-1.0, +1.0], so min_z = -1.0 -> loc_z = 0.25 - (-1.0) = 1.25.
        placed = self.merged_calls[-1][0]["parts"][0]["placements"][0]
        self.assertAlmostEqual(placed["location"][2], 1.25, places=5)

    def test_part_source_file_security_drivers_checkpoint_save_error_and_preemptive_revoke(self):
        """source_file refuses private roots/symlinks/bad magic/scripted drivers; save/checkpoint errors abort;
        Disconnect preempts a running part edit immediately and reconnect allocates a fresh unique folder."""
        # 1. Private state file & symlinked source_file & non-blend magic refused.
        secret_blend = Path(self.state) / "checkpoints" / "other.blend"
        secret_blend.parent.mkdir(parents=True, exist_ok=True)
        secret_blend.write_bytes(b"BLENDER_SECRET")
        r_priv = self.call_mcp("angelo_part_open", {"name": "steal", "source_file": str(secret_blend)})
        self.assertTrue(r_priv["isError"])

        real_blend = self.root / "seed.blend"
        real_blend.write_bytes(b"BLENDER_SEED")
        link_blend = self.root / "seed_link.blend"
        link_blend.symlink_to(real_blend)
        r_link = self.call_mcp("angelo_part_open", {"name": "symlink", "source_file": str(link_blend)})
        self.assertTrue(r_link["isError"])

        fake_blend = self.root / "not_a_blend.blend"
        fake_blend.write_bytes(b"NOT_BLENDER_MAGIC")
        r_magic = self.call_mcp("angelo_part_open", {"name": "badmagic", "source_file": str(fake_blend)})
        self.assertTrue(r_magic["isError"])

        # 2. source_file with scripted Python drivers is refused by isolated vet_source before part becomes ready.
        self.env.part_client_factory = lambda path: WorkerDirectClient(
            path, environ={},
            worker_factory=lambda p, environ=None: FakeWorkerProcess(
                p, environ=environ,
                vet_result={"ok": False, "scripted_drivers": ["objects:EvilRig"], "auto_texts": [], "relative_paths": []},
            ),
        )
        r_drv = self.call_mcp("angelo_part_open", {"name": "evil", "source_file": str(real_blend)})
        self.assertTrue(r_drv["isError"])
        self.assertIn("scripted Python drivers", r_drv["structuredContent"]["message"])

        # 3. Worker save failure aborts merge (never silently merges stale file).
        self.env.part_client_factory = lambda path: WorkerDirectClient(
            path, environ={},
            worker_factory=lambda p, environ=None: FakeWorkerProcess(p, environ=environ, save_error="disk full"),
        )
        p_save = self.call_mcp("angelo_part_open", {"name": "savefail"})
        self.assertFalse(p_save["isError"], p_save)
        m_save = self.call_mcp("angelo_part_merge", {"parts": [{"part": p_save["structuredContent"]["part"]}]})
        self.assertTrue(m_save["isError"])
        self.assertIn("disk full", m_save["structuredContent"]["message"])
        self.call_mcp("angelo_part_close", {"part": "all"})

        # 4. Checkpoint failure aborts merge before touching scene; RequireAskForEdits blocks part edits.
        edit_gate = threading.Event()
        workers = []
        self.env.part_client_factory = lambda path: WorkerDirectClient(
            path, environ={},
            worker_factory=lambda p, environ=None: (workers.append(
                FakeWorkerProcess(p, environ=environ, edit_gate=edit_gate)) or workers[-1]),
        )
        p_ok = self.call_mcp("angelo_part_open", {"name": "chk"})
        self.assertFalse(p_ok["isError"], p_ok)
        part_id = p_ok["structuredContent"]["part"]
        first_dir = workers[-1].part.parent

        ctrl = self.host.conversation(self.name, create=False)
        ctrl.checkpoint_factory = lambda: (_ for _ in ()).throw(RuntimeError("checkpoint denied"))
        m_chk = self.call_mcp("angelo_part_merge", {"parts": [{"part": part_id}]})
        self.assertTrue(m_chk["isError"])
        self.assertIn("checkpoint", m_chk["structuredContent"]["message"].lower())
        ctrl.checkpoint_factory = None

        # RequireAskForEdits refuses mutating part edit (not just merge).
        managed_policy.reset(Policy(require_ask_for_edits=True))
        self.host.pump()
        r_ask = self.call_mcp("angelo_create_cube", {"name": "NoAsk", "size": 1.0, "location": [0, 0, 0], "part": part_id})
        self.assertTrue(r_ask["isError"])
        self.assertEqual(r_ask["structuredContent"]["code"], "refused")
        managed_policy.reset(Policy())
        self.host.pump()

        # 5. Disconnect preempts a blocked part edit immediately (does not stall on client.lock),
        #    and reconnecting allocates a fresh unique directory!
        key = AppRegistry(self.state).key(self.name)
        box, done = {}, threading.Event()

        def run_blocked_edit():
            box["val"] = cli_client.run(
                {"command": "call", "args": {"tool": "angelo_create_cube",
                                             "arguments": {"name": "Blocked", "size": 1.0, "location": [0, 0, 0]},
                                             "part": part_id, "id": "preempt-1", "wait": 5}},
                self.state, self.name, 10, key=key,
            )
            done.set()

        t = threading.Thread(target=run_blocked_edit, daemon=True)
        t.start()
        time.sleep(0.1)
        self.tick()
        angelo_guard_twin.harness(AppRegistry(self.state).disconnect, self.name)
        deadline = time.monotonic() + CAP_S
        while not done.is_set() and time.monotonic() < deadline:
            self.tick()
            time.sleep(0.01)
        self.assertTrue(done.is_set(), "Disconnect must preempt running part edit without edit_gate ever opening")
        self.assertFalse(edit_gate.is_set())
        self.assertEqual(box["val"]["code"], "unavailable")

        # Reconnect and open another part with the same name -> fresh unique directory, never reusing first_dir!
        angelo_guard_twin.harness(AppRegistry(self.state).connect, "claude_code", self.name)
        self.host.pump()
        p_new = self.call_mcp("angelo_part_open", {"name": "chk"})
        self.assertFalse(p_new["isError"], p_new)
        self.assertNotEqual(workers[-1].part.parent, first_dir)

    def test_direct_catalog_scene_settings_job_cancel_and_exact_schema(self):
        """angelo_job_cancel refused under look-only; exact_schema_for returns compact schema;
        angelo_scene_settings populates scene_handle; part schema param only on worker-compatible tools."""
        # 1. part param only attached to worker-compatible (reads | edits) - {SCRIPT}.
        reads, edits = worker_refusals.worker_tools()
        allowed_part = (reads | edits) - {SCRIPT}
        for entry in external_mcp_tools.DIRECT_MCP_TOOLS:
            props = (entry.get("inputSchema") or {}).get("properties") or {}
            if entry["name"] in allowed_part:
                self.assertIn("part", props, entry["name"])
            else:
                self.assertNotIn("part", props, entry["name"])

        # 2. exact_schema_for returns compact schema (not TypeError fallback to 324KB raw schema).
        schema = external_direct.exact_schema_for("angelo_scene_program")
        self.assertIsInstance(schema, dict)
        self.assertIn("$defs", schema)

        # 3. angelo_job_cancel is NOT in DIRECT_READ_TOOLS -> refused under look-only.
        managed_policy.reset(Policy(allow_external_app_steering=False))
        self.host.pump()
        denied = self.call_mcp("angelo_job_cancel", {"job_id": "job-1"})
        self.assertTrue(denied["isError"])
        self.assertEqual(denied["structuredContent"]["code"], app_policy.REASON)
        managed_policy.reset(Policy())
        self.host.pump()

        # 4. angelo_scene_settings populates table.scene_handle and inferred settings revision after delivery.
        res = self.call_mcp("angelo_scene_settings", {})
        self.assertFalse(res["isError"], res)
        self.tick()
        ctrl = self.host.conversation(self.name, create=False)
        table = self.host._direct_table(ctrl)
        self.assertEqual(table.scene_handle, SCENE_HANDLE)
        self.assertEqual(table.bound_revision(SCENE_HANDLE), SCENE_REV)

        # 5. Revoked direct call id becomes a tombstone in _direct_evicted.
        ok = self.call_cli_wire({"command": "call", "args": {
            "tool": "angelo_inspect_scene", "arguments": {}, "id": "tomb-1", "wait": 5}})
        self.assertEqual(ok["code"], "ok")
        self.host.revoke_direct(self.name, "Disconnected", looking=False)
        reused = self.call_cli_wire({"command": "call", "args": {
            "tool": "angelo_inspect_scene", "arguments": {}, "id": "tomb-1", "wait": 5}})
        self.assertEqual(reused["code"], "invalid")


class BackgroundHeadlessModeTests(unittest.TestCase):
    def setUp(self):
        managed_policy.reset(Policy())
        self.addCleanup(managed_policy.reset)
        self.root = Path(tempfile.mkdtemp(prefix="sbg-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = self.root / "state"
        self.state.mkdir()
        self.blend = self.root / "hero.blend"
        self.blend.write_bytes(b"BLENDER_HERO")

    def test_mcp_background_mode_opens_working_copy_routes_direct_tools_and_closes(self):
        name = AppRegistry(self.state).connect("claude_code")
        out = io.StringIO()
        server = Server(name, self.state, stdout=out)
        server._background_worker_factory = lambda p, environ=None: FakeWorkerProcess(p, environ=environ)

        opened = server.call(1, {"name": "angelo_open_file",
                                 "arguments": {"file": str(self.blend), "mode": "background"}})
        self.assertFalse(opened["isError"], opened)
        sc = opened["structuredContent"]
        self.assertEqual(sc["mode"], "background")
        working = Path(sc["working_file"])
        self.assertNotEqual(working, self.blend)
        self.assertTrue(working.is_file())

        # Status reports background mode; angelo_show reports clean not_available.
        st = server.call(2, {"name": "angelo_file_status", "arguments": {}})
        self.assertEqual(st["structuredContent"]["mode"], "background")
        shown = server.call(3, {"name": "angelo_show", "arguments": {}})
        self.assertTrue(shown["isError"])
        self.assertEqual(shown["structuredContent"]["code"], "not_available")

        # Direct tools route to the background worker (zero GUI, zero socket!).
        insp = server.call(4, {"name": "angelo_inspect_scene", "arguments": {}})
        self.assertFalse(insp["isError"], insp)
        self.assertEqual(insp["structuredContent"]["objects"][0]["handle"], "o1")

        view = server.call(5, {"name": "angelo_view", "arguments": {"views": ["ISO"]}})
        self.assertFalse(view["isError"], view)
        self.assertTrue(any(item.get("type") == "image" for item in view["content"]))

        edit = server.call(6, {"name": "angelo_create_cube",
                               "arguments": {"name": "Sword", "size": 1.0, "location": [0.0, 0.0, 0.0]}})
        self.assertFalse(edit["isError"], edit)

        closed = server.call(7, {"name": "angelo_close_file", "arguments": {}})
        self.assertFalse(closed["isError"], closed)
        self.assertEqual(closed["structuredContent"]["saved_to"], str(working))

    def test_standalone_cli_file_mode_and_policy_gates(self):
        factory = lambda p, environ=None: FakeWorkerProcess(p, environ=environ)
        # tools listing needs no Blender launch.
        opts_tools = cli_client.parser().parse_args(["--file", str(self.blend), "tools"])
        env_tools = external_background.run_cli(opts_tools, cli_client.build_request(opts_tools), self.state, {})
        self.assertEqual(env_tools["code"], "ok")
        self.assertTrue(len(env_tools["result"]["tools"]) > 15)

        # Read-only call leaves ZERO extra copy files beside hero.blend!
        opts_read = cli_client.parser().parse_args(["--file", str(self.blend), "call", "angelo_inspect_scene", "{}"])
        env_read = external_background.run_cli(opts_read, cli_client.build_request(opts_read), self.state, {},
                                               worker_factory=factory)
        self.assertEqual(env_read["code"], "ok", env_read)
        self.assertEqual(sorted(p.name for p in self.root.glob("*.blend")), ["hero.blend"])

        # Mutating call with --output writes to the specified output file.
        out_blend = self.root / "hero_out.blend"
        opts_edit = cli_client.parser().parse_args([
            "--file", str(self.blend), "--output", str(out_blend),
            "call", "angelo_create_cube", '{"name":"Shield","size":1.0,"location":[0,0,0]}',
        ])
        env_edit = external_background.run_cli(opts_edit, cli_client.build_request(opts_edit), self.state, {},
                                               worker_factory=factory)
        self.assertEqual(env_edit["code"], "ok", env_edit)
        self.assertTrue(out_blend.is_file())
        self.assertEqual(env_edit["result"]["saved_to"], str(out_blend))

        # Kill switch blocks everything.
        env_kill = external_background.run_cli(opts_read, cli_client.build_request(opts_read), self.state,
                                               {"ANGELO_DISABLE_LOCAL_CLI": "1"}, worker_factory=factory)
        self.assertEqual(env_kill["code"], "refused")

        # RequireAskForEdits allows background reads but refuses background edits.
        managed_policy.reset(Policy(require_ask_for_edits=True))
        with mock.patch.object(managed_policy, "reload", return_value=Policy(require_ask_for_edits=True)):
            r_ok = external_background.run_cli(opts_read, cli_client.build_request(opts_read), self.state, {},
                                               worker_factory=factory)
            e_ref = external_background.run_cli(opts_edit, cli_client.build_request(opts_edit), self.state, {},
                                                worker_factory=factory)
        self.assertEqual(r_ok["code"], "ok")
        self.assertEqual(e_ref["code"], "refused")

    def test_background_policy_disconnect_overwrite_permissions_concurrency_and_batch(self):
        """Covers M3, M4, M7, S9, S10, S11, S12, S13, X-P1#2/#3/#8, X-P2#10/#18/#23."""
        factory = lambda p, environ=None: FakeWorkerProcess(p, environ=environ)

        # 1. Existing --output is NEVER overwritten or deleted (even on read or failed worker).
        existing_out = self.root / "precious.blend"
        existing_out.write_bytes(b"BLENDER_PRECIOUS_DATA")
        opts_read_out = cli_client.parser().parse_args([
            "--file", str(self.blend), "--output", str(existing_out), "call", "angelo_inspect_scene", "{}"])
        res_ro = external_background.run_cli(opts_read_out, cli_client.build_request(opts_read_out), self.state, {},
                                             worker_factory=factory)
        self.assertEqual(res_ro["code"], "invalid")
        self.assertEqual(existing_out.read_bytes(), b"BLENDER_PRECIOUS_DATA")

        opts_edit_out = cli_client.parser().parse_args([
            "--file", str(self.blend), "--output", str(existing_out),
            "call", "angelo_create_cube", '{"name":"Clobber","size":1,"location":[0,0,0]}'])
        res_eo = external_background.run_cli(opts_edit_out, cli_client.build_request(opts_edit_out), self.state, {},
                                             worker_factory=factory)
        self.assertEqual(res_eo["code"], "invalid")
        self.assertEqual(existing_out.read_bytes(), b"BLENDER_PRECIOUS_DATA")

        # 2. Standalone CLI --file enforces AllowExternalApps=false and AllowExternalAppSteering=false.
        opts_edit_new = cli_client.parser().parse_args([
            "--file", str(self.blend), "--in-place",
            "call", "angelo_create_cube", '{"name":"Blocked","size":1,"location":[0,0,0]}'])
        with mock.patch.object(managed_policy, "reload", return_value=Policy(allow_external_apps=False)):
            denied_apps = external_background.run_cli(opts_edit_new, cli_client.build_request(opts_edit_new),
                                                      self.state, {}, worker_factory=factory)
        self.assertEqual(denied_apps["code"], "refused")
        with mock.patch.object(managed_policy, "reload", return_value=Policy(allow_external_app_steering=False)):
            denied_steer = external_background.run_cli(opts_edit_new, cli_client.build_request(opts_edit_new),
                                                       self.state, {}, worker_factory=factory)
        self.assertEqual(denied_steer["code"], "refused")

        # 3. CLI --wait nan raises UsageError (no infinite loop).
        opts_nan = cli_client.parser().parse_args(["call", "angelo_inspect_scene", "{}", "--wait", "nan"])
        with self.assertRaises(cli_client.UsageError):
            cli_client.build_request(opts_nan)

        # 4. CLI --file batch chains inspect -> angelo_scene_object(o1) + edits in ONE worker, keeping stdout clean JSON!
        batch_out = self.root / "batched.blend"
        batch_workers = []

        def noisy_factory(p, environ=None):
            w = FakeWorkerProcess(p, environ=environ, noisy_stdout=True)
            batch_workers.append(w)
            return w

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        calls_json = json.dumps([
            {"tool": "angelo_inspect_scene", "arguments": {}},
            {"tool": "angelo_scene_object", "arguments": {"object": "o1"}},
            {"tool": "angelo_create_cube", "arguments": {"name": "BatchCube", "size": 1.0, "location": [0, 0, 0]}},
        ])
        with mock.patch.object(external_background, "WorkerDirectClient",
                               lambda target, **kw: WorkerDirectClient(target, environ=kw.get("environ"),
                                                                       worker_factory=noisy_factory)), \
                mock.patch.object(sys, "stdout", stdout_buf), mock.patch.object(sys, "stderr", stderr_buf):
            code = cli_client.main(["--state-dir", str(self.state), "--file", str(self.blend),
                                    "--output", str(batch_out), "batch", calls_json], environ={})
        self.assertEqual(code, 0, stdout_buf.getvalue() + stderr_buf.getvalue())
        parsed = json.loads(stdout_buf.getvalue())
        self.assertEqual(parsed["code"], "ok")
        self.assertEqual(len(parsed["result"]["calls"]), 3)
        self.assertEqual(parsed["result"]["calls"][1]["result"]["object"], "o1")
        obj_exec = [c for c in batch_workers[0].calls if c[0] == "execute" and c[1].get("name") == "angelo_scene_object"]
        self.assertEqual(obj_exec[0][1]["arguments"]["object"], HANDLE_A)
        self.assertTrue(batch_out.is_file())
        self.assertIn("noisy worker diagnostic", stderr_buf.getvalue())

        # 5. MCP mode='background': rejects relative paths, preserves 0600 permissions, respects approval floor,
        #    blocks concurrent double-open, revokes IMMEDIATELY on Disconnect, and expires on idle!
        angelo_guard_twin.strict_for(self)
        name = angelo_guard_twin.harness(AppRegistry(self.state).connect, "claude_code")
        server = Server(name, self.state, stdout=io.StringIO())
        server._background_worker_factory = factory

        # Relative path refused.
        rel = server.call(1, {"name": "angelo_open_file", "arguments": {"file": "relative.blend", "mode": "background"}})
        self.assertTrue(rel["isError"])
        self.assertEqual(rel["structuredContent"]["code"], "invalid")

        # Look-only refuses opening a file without Angelo's window (action="open_file").
        with mock.patch.object(managed_policy, "reload", return_value=Policy(allow_external_app_steering=False)):
            look_ref = server.call(2, {"name": "angelo_open_file",
                                       "arguments": {"file": str(self.blend), "mode": "background"}})
        self.assertTrue(look_ref["isError"])
        self.assertEqual(look_ref["structuredContent"]["code"], "organization_policy")

        # 0600 source permissions preserved on working copy + concurrent double-open only launches ONE worker.
        secret_src = self.root / "private_src.blend"
        secret_src.write_bytes(b"BLENDER_PRIVATE")
        os.chmod(secret_src, 0o600)
        gate = threading.Event()
        spawned = []
        server._background_worker_factory = lambda p, environ=None: (
            spawned.append(FakeWorkerProcess(p, environ=environ, start_gate=gate)) or spawned[-1])
        res1_box = {}
        t1 = threading.Thread(target=lambda: res1_box.setdefault(
            "r", server.call(3, {"name": "angelo_open_file",
                                 "arguments": {"file": str(secret_src), "mode": "background"}})))
        t1.start()
        time.sleep(0.05)
        res2 = server.call(4, {"name": "angelo_open_file",
                               "arguments": {"file": str(secret_src), "mode": "background"}})
        gate.set()
        t1.join(timeout=CAP_S)
        self.assertTrue(res2["isError"])
        self.assertEqual(res2["structuredContent"]["code"], "busy")
        self.assertFalse(res1_box["r"]["isError"], res1_box["r"])
        self.assertEqual(len(spawned), 1)
        copy_path = Path(res1_box["r"]["structuredContent"]["working_file"])
        if os.name != "nt":
            self.assertEqual(os.stat(copy_path).st_mode & 0o777, 0o600)

        # Disconnect IMMEDIATELY revokes the open background session, and follow-up calls return no_file
        # instead of silently falling through to Angelo's open GUI window!
        angelo_guard_twin.harness(AppRegistry(self.state).disconnect, name)
        after_disc = server.call(5, {"name": "angelo_create_cube",
                                     "arguments": {"name": "AfterDisc", "size": 1, "location": [0, 0, 0]}})
        self.assertTrue(after_disc["isError"])
        self.assertFalse(spawned[0].alive())
        # Even after reconnecting, expired background session refuses direct calls until angelo_close_file / reopen!
        angelo_guard_twin.harness(AppRegistry(self.state).connect, "claude_code", name)
        no_fallthrough = server.call(50, {"name": "angelo_create_cube",
                                          "arguments": {"name": "NoLeak", "size": 1, "location": [0, 0, 0]}})
        self.assertTrue(no_fallthrough["isError"])
        self.assertEqual(no_fallthrough["structuredContent"]["code"], "no_file")
        cleared = server.call(51, {"name": "angelo_close_file", "arguments": {}})
        self.assertFalse(cleared["isError"], cleared)
        self.assertFalse(getattr(server, "_background_expired", False))

        # Reconnect with READ_ONLY approval floor: opens read-only (zero disk copy) and refuses edits!
        name2 = angelo_guard_twin.harness(AppRegistry(self.state).connect, "claude_code")
        AppRegistry(self.state).record_end(name2, "READ_ONLY")
        server2 = Server(name2, self.state, stdout=io.StringIO())
        server2._background_worker_factory = factory
        ro_open = server2.call(6, {"name": "angelo_open_file",
                                   "arguments": {"file": str(self.blend), "mode": "background"}})
        self.assertFalse(ro_open["isError"], ro_open)
        self.assertTrue(ro_open["structuredContent"]["read_only"])
        self.assertEqual(Path(ro_open["structuredContent"]["working_file"]), self.blend)
        ro_edit = server2.call(7, {"name": "angelo_create_cube",
                                   "arguments": {"name": "NoEdit", "size": 1, "location": [0, 0, 0]}})
        self.assertTrue(ro_edit["isError"])
        self.assertEqual(ro_edit["structuredContent"]["code"], "refused")
        server2.end_sessions()

        # Idle timeout closes BackgroundSession automatically.
        name3 = angelo_guard_twin.harness(AppRegistry(self.state).connect, "codex", "codex-idle")
        sess = external_background.BackgroundSession(
            self.blend, self.blend, read_only=True, state_directory=self.state, client_label=name3,
            worker_factory=factory, idle_seconds=0.05,
        )
        sess.open()
        deadline = time.monotonic() + CAP_S
        while sess.client.alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(sess.client.alive())

    def test_round2_audit_regressions(self):
        """Embedded node_tree drivers, fail-closed vet_source, linked libs, blank --output, failed batch rollback,
        PID-safe part sweep, recovery_barrier preservation, and accurate angelo_not_open classification."""
        from types import SimpleNamespace
        from angelo_agent import external_parts, worker_merge

        # 1. Embedded Material.node_tree scripted driver is caught by worker_merge._scripted_datablocks!
        drv = SimpleNamespace(type="SCRIPTED")
        fc = SimpleNamespace(driver=drv)
        tree = SimpleNamespace(animation_data=SimpleNamespace(drivers=[fc]), nodes=[])
        mat = SimpleNamespace(name="EvilMat", session_uid=42, animation_data=None, node_tree=tree)
        fake_bpy = SimpleNamespace(data=SimpleNamespace(materials=[mat], texts=[]))
        with mock.patch("angelo_agent.worker_material_check.added_kinds", return_value=("materials", "texts")):
            found = worker_merge._scripted_datablocks(fake_bpy, {42})
        self.assertTrue(any("EvilMat" in item and "node tree" in item for item in found), found)

        # 2. Standalone CLI: blank new --output does NOT create a 0-byte .blend before worker_main.open_part.
        new_src = self.root / "brand_new.blend"
        new_out = self.root / "brand_new_out.blend"
        saw_existing = []

        def blank_worker_factory(path, environ=None):
            saw_existing.append(Path(path).exists())
            return FakeWorkerProcess(path, environ=environ)

        opts = cli_client.parser().parse_args([
            "--state-dir", str(self.state), "--file", str(new_src), "--output", str(new_out),
            "call", "angelo_create_cube", '{"name":"NewCube","size":1,"location":[0,0,0]}',
        ])
        req = cli_client.build_request(opts)
        res_blank = external_background.run_cli(opts, req, self.state, worker_factory=blank_worker_factory)
        self.assertEqual(res_blank["code"], "ok", res_blank)
        self.assertEqual(saw_existing, [False], "Worker input must be absent so worker_main.open_part initializes blank scene")
        self.assertTrue(new_out.is_file())

        # 3. Standalone CLI batch: if step 2 fails after step 1 edited, staged --output is NOT published!
        batch_out = self.root / "batch_fail_out.blend"

        class FailSecondWorker(FakeWorkerProcess):
            def request(self, op, timeout=60.0, **fields):
                if op == "execute" and fields.get("name") == "angelo_set_transform":
                    return {"result": {"error": "object missing", "error_code": "VALIDATION", "scene_changed": False}}
                return super().request(op, timeout=timeout, **fields)

        opts_b = cli_client.parser().parse_args([
            "--state-dir", str(self.state), "--file", str(self.blend), "--output", str(batch_out),
            "batch", json.dumps([
                {"tool": "angelo_create_cube", "arguments": {"name": "Step1", "size": 1, "location": [0, 0, 0]}},
                {"tool": "angelo_set_transform", "arguments": {"object": "Nope", "location": [1, 0, 0]}},
            ]),
        ])
        req_b = cli_client.build_request(opts_b)
        res_b = external_background.run_cli(opts_b, req_b, self.state,
                                            worker_factory=lambda p, environ=None: FailSecondWorker(p, environ=environ))
        self.assertNotEqual(res_b["code"], "ok")
        self.assertFalse(batch_out.exists(), "Staged --output must NOT be published when a later batch step fails")

        # 4. In-place batch failure after step 1 edited reports partial_changes_possible=True honestly.
        in_place_src = self.root / "inplace_fail.blend"
        in_place_src.write_bytes(b"BLENDER_INPLACE")
        opts_ip = cli_client.parser().parse_args([
            "--state-dir", str(self.state), "--file", str(in_place_src), "--in-place",
            "batch", json.dumps([
                {"tool": "angelo_create_cube", "arguments": {"name": "Step1", "size": 1, "location": [0, 0, 0]}},
                {"tool": "angelo_set_transform", "arguments": {"object": "Nope", "location": [1, 0, 0]}},
            ]),
        ])
        req_ip = cli_client.build_request(opts_ip)
        res_ip = external_background.run_cli(opts_ip, req_ip, self.state,
                                             worker_factory=lambda p, environ=None: FailSecondWorker(p, environ=environ))
        self.assertNotEqual(res_ip["code"], "ok")
        self.assertTrue(res_ip["result"].get("partial_changes_possible"), res_ip)

        # 5. Standalone CLI honors explicit --client against ExternalApps allowlist.
        cc_name = angelo_guard_twin.harness(AppRegistry(self.state).connect, "claude_code")
        opts_c = cli_client.parser().parse_args([
            "--state-dir", str(self.state), "--client", cc_name, "--file", str(self.blend), "status",
        ])
        req_c = cli_client.build_request(opts_c)
        with mock.patch.object(managed_policy, "reload",
                               return_value=Policy(external_app_kinds=frozenset({"claude_code"}))):
            allowed_res = external_background.run_cli(opts_c, req_c, self.state, client=cc_name)
            denied_res = external_background.run_cli(opts_c, req_c, self.state, client=None)
        self.assertEqual(allowed_res["code"], "ok", allowed_res)
        self.assertEqual(denied_res["code"], "refused", denied_res)

        # 6. Read-only _is_private_path never creates used-private-stores.json and matches macOS case-folded paths.
        fresh_data = self.root / "fresh_appdata"
        fresh_env = dict(os.environ, XDG_DATA_HOME=str(fresh_data), ANGELO_DATA_DIR=str(fresh_data))
        self.assertTrue(external_background._is_private_path(
            self.state / "secrets.blend", state_directory=self.state, environ=fresh_env,
        ))
        self.assertFalse((fresh_data / "used-private-stores.json").exists())

        # 7. _call_request does NOT misclassify host-returned unavailable (with toolset_version) as angelo_not_open.
        name3 = angelo_guard_twin.harness(AppRegistry(self.state).connect, "claude_code")
        server3 = Server(name3, self.state, stdout=io.StringIO())
        server3.request = lambda req, wait: {"code": "unavailable", "message": "Part p1 is no longer running",
                                             "toolset_version": 68, "document": "doc-1"}
        r_host = server3._call_request({"tool": "angelo_view", "arguments": {}, "id": "x"}, 5.0)
        self.assertEqual(r_host["code"], "unavailable")
        server3.request = lambda req, wait: {"code": "unavailable", "message": "Angelo is not reachable"}
        r_down = server3._call_request({"tool": "angelo_view", "arguments": {}, "id": "x"}, 5.0)
        self.assertEqual(r_down["code"], "angelo_not_open")
        server3.end_sessions()

        # 8. PID-safe part sweep: live PID marker is preserved; dead PID marker is swept.
        par_root = self.state / "parallel" / "external" / "claude-code"
        live_dir = par_root / "p1-live"
        dead_dir = par_root / "p2-dead"
        live_dir.mkdir(parents=True)
        dead_dir.mkdir(parents=True)
        (live_dir / external_parts._OWNER_FILE).write_text(json.dumps({"pid": os.getppid()}), encoding="utf-8")
        (dead_dir / external_parts._OWNER_FILE).write_text(json.dumps({"pid": 99999999}), encoding="utf-8")
        self.assertTrue(external_parts._part_owner_alive(live_dir))
        self.assertFalse(external_parts._part_owner_alive(dead_dir))

        # 9. Controller.open_external_direct preserves active recovery_barrier hold across non-qualifying reads.
        from angelo_agent.controller import Controller
        ctrl = Controller(str(self.state))
        self.addCleanup(ctrl.close)
        ctrl.recovery_barrier.pending = {"code": "UNKNOWN", "holding": True, "targets": ["obj1"], "read": set(),
                                         "gone": set(), "closed": False, "before": {"obj1": {"a": 1}}, "changes": [],
                                         "current": [], "unexplained": [], "not_captured": [], "bytes": 0}
        fence = ctrl.open_external_direct("claude-code")
        self.assertIsNotNone(ctrl.recovery_barrier.pending, "open_external_direct must NOT wipe active recovery hold")
        self.assertEqual(ctrl.recovery_barrier.pending["before"], {"obj1": {"a": 1}})
        ctrl.close_external_direct(fence)

        # 10. Request-only closed recovery_barrier hold resets on next open_external_direct.
        ctrl.recovery_barrier.pending = {"code": "UNKNOWN", "holding": True, "targets": [], "read": set(),
                                         "gone": set(), "closed": True, "before": {}, "changes": [],
                                         "current": [], "unexplained": [], "not_captured": [], "bytes": 0}
        fence2 = ctrl.open_external_direct("claude-code")
        self.assertIsNone(ctrl.recovery_barrier.pending, "closed request-only hold must reset at next request")
        ctrl.close_external_direct(fence2)

        # 11. 17th linked library pointing into private state is caught (uncapped vet_source).
        many_libs = [{"name": f"Lib{i}", "filepath": str(self.root / f"safe_{i}.blend")} for i in range(16)]
        many_libs.append({"name": "Evil17", "filepath": str(self.state / "secret.blend")})
        fake_client = SimpleNamespace(vet_source=lambda check_relative=False: {
            "ok": True, "scripted_drivers": [], "auto_texts": [], "relative_paths": [],
            "linked_libraries": many_libs, "external_paths": [],
        })
        with self.assertRaises(ValueError):
            external_background._vet_background_source(
                fake_client, self.blend, self.blend, state_directory=self.state,
            )

        # 12. Blank MCP output= stages privately and never deletes a foreign file arriving concurrently at target.
        foreign_out = self.root / "raced_out.blend"
        missing_src = self.root / "missing_src.blend"
        name4 = angelo_guard_twin.harness(AppRegistry(self.state).connect, "claude_code")
        server4 = Server(name4, self.state, stdout=io.StringIO())

        def racing_worker(p, environ=None):
            # Simulate another process creating foreign_out while the blank staging worker starts!
            if not foreign_out.exists():
                foreign_out.write_bytes(b"FOREIGN_PRECIOUS")
            return FakeWorkerProcess(p, environ=environ)

        server4._background_worker_factory = racing_worker
        r_race = server4.call(60, {"name": "angelo_open_file",
                                   "arguments": {"file": str(missing_src), "mode": "background",
                                                 "output": str(foreign_out)}})
        self.assertTrue(r_race["isError"])
        self.assertEqual(foreign_out.read_bytes(), b"FOREIGN_PRECIOUS", "Foreign file must NEVER be overwritten or deleted")
        server4.end_sessions()

        # 13. Mid-batch named-app Disconnect in standalone CLI aborts without publishing staged output!
        disc_name = angelo_guard_twin.harness(AppRegistry(self.state).connect, "claude_code")
        disc_out = self.root / "disc_batch_out.blend"

        class DisconnectMidBatchWorker(FakeWorkerProcess):
            def request(self, op, timeout=60.0, **fields):
                res = super().request(op, timeout=timeout, **fields)
                if op == "execute" and fields.get("name") == "angelo_create_cube":
                    angelo_guard_twin.harness(AppRegistry(self.state).disconnect, disc_name)
                return res

        opts_d = cli_client.parser().parse_args([
            "--state-dir", str(self.state), "--client", disc_name,
            "--file", str(self.blend), "--output", str(disc_out),
            "batch", json.dumps([
                {"tool": "angelo_create_cube", "arguments": {"name": "BeforeDisc", "size": 1, "location": [0, 0, 0]}},
                {"tool": "angelo_inspect_scene", "arguments": {}},
            ]),
        ])
        req_d = cli_client.build_request(opts_d)
        res_d = external_background.run_cli(
            opts_d, req_d, self.state, client=disc_name,
            worker_factory=lambda p, environ=None: DisconnectMidBatchWorker(p, environ=environ),
        )
        self.assertEqual(res_d["code"], "unavailable", res_d)
        self.assertFalse(disc_out.exists(), "Staged output must NOT publish after mid-batch Disconnect")

        # 14. embedded_holders uses as_pointer() so shared DAG wrappers visit once and distinct pointers never collide.
        seen_ids, pinned = set(), []
        shared_a = SimpleNamespace(as_pointer=lambda: 0x1234, animation_data=None, nodes=[])
        shared_b = SimpleNamespace(as_pointer=lambda: 0x1234, animation_data=None, nodes=[])
        distinct = SimpleNamespace(as_pointer=lambda: 0x5678, animation_data=None, nodes=[])
        root_blk = SimpleNamespace(as_pointer=lambda: 0x1000, node_tree=SimpleNamespace(
            as_pointer=lambda: 0x1100,
            nodes=[SimpleNamespace(node_tree=shared_a), SimpleNamespace(node_tree=shared_b),
                   SimpleNamespace(node_tree=distinct)],
        ))
        visited = list(worker_merge.embedded_holders(root_blk, seen=seen_ids, pinned=pinned))
        ptrs = [h.as_pointer() for h, _ in visited]
        self.assertEqual(sorted(ptrs), [0x1000, 0x1100, 0x1234, 0x5678])

        # 15. Bare relative '../' linked library into private state is refused (never skipped!).
        rel_to_state = os.path.relpath(str(self.state / "secret.blend"), str(self.blend.parent))
        fake_rel_client = SimpleNamespace(vet_source=lambda check_relative=False: {
            "ok": True, "scripted_drivers": [], "auto_texts": [], "relative_paths": [],
            "linked_libraries": [{"name": "Rel", "filepath": rel_to_state, "abspath": ""}], "external_paths": [],
        })
        with self.assertRaises(ValueError):
            external_background._vet_background_source(
                fake_rel_client, self.blend, self.blend, state_directory=self.state,
            )

        # 16. Lazy idle expiry via BackgroundSession.status() invokes on_expired callback.
        expired_seen = []
        sess_exp = external_background.BackgroundSession(
            self.blend, self.blend, read_only=True, state_directory=self.state,
            worker_factory=lambda p, environ=None: FakeWorkerProcess(p, environ=environ),
            idle_seconds=0.01, on_expired=expired_seen.append,
        )
        sess_exp.open()
        sess_exp.last_used -= 10.0
        st = sess_exp.status()
        self.assertTrue(st.get("closed"))
        self.assertEqual(expired_seen, [sess_exp])

    def test_codex_round4_signoff_regressions(self):
        """Regression tests pinning all 10 Round 4 findings (ownership race, indirect lib rebase,
        delivery-gated recovery, publish-time revocation, persistent worker holds, closed-hold reset,
        in-place retry suppression, bounded asset-heavy vet_source, short Windows stage names,
        parallel part-count lease probing)."""
        from angelo_agent import (
            cli_client, external_background, external_cli_protocol as protocol,
            external_direct, external_parts, external_service, worker_host, worker_merge, worker_part_counts,
        )
        from angelo_agent.external_clients import AppRegistry
        from angelo_agent.external_mcp import Server
        from angelo_agent.request_recovery import RecoveryBarrier
        from angelo_agent.refusal_codes import RefusalError
        from types import SimpleNamespace
        from unittest.mock import patch

        # 1. Blank output race right after prepare_target_plan() returns: foreign file is NEVER opened or deleted.
        foreign_raced = self.root / "raced_after_plan.blend"
        missing_src = self.root / "absent_source_r4.blend"
        name_r4 = angelo_guard_twin.harness(AppRegistry(self.state).connect, "claude_code")
        server_r4 = Server(name_r4, self.state, stdout=io.StringIO())
        real_plan = external_background.prepare_target_plan

        def racing_plan(*args, **kwargs):
            plan = real_plan(*args, **kwargs)
            # Foreign process creates the target path immediately after prepare_target_plan() returns!
            foreign_raced.write_bytes(b"FOREIGN_DO_NOT_TOUCH")
            return plan

        server_r4._background_worker_factory = lambda p, environ=None: FakeWorkerProcess(p, environ=environ)
        with patch.object(external_background, "prepare_target_plan", side_effect=racing_plan):
            r_raced = server_r4.call(70, {"name": "angelo_open_file",
                                          "arguments": {"file": str(missing_src), "mode": "background",
                                                        "output": str(foreign_raced)}})
        self.assertTrue(r_raced["isError"], r_raced)
        self.assertEqual(foreign_raced.read_bytes(), b"FOREIGN_DO_NOT_TOUCH")
        server_r4.end_sessions()

        # 2. Bounded asset-heavy vet_source (2,001 images): checks 100% of assets while keeping IPC reply < 4 KiB.
        many_images = [SimpleNamespace(name=f"img_{i}", filepath=str(self.root / f"tex_{i}.png"),
                                       packed_file=None, packed_files=None, is_archive=False, library=None)
                       for i in range(2000)]
        many_images.append(SimpleNamespace(name="secret_img", filepath=str(self.state / "secret.png"),
                                           packed_file=None, packed_files=None, is_archive=False, library=None))
        fake_bpy = SimpleNamespace(
            data=SimpleNamespace(
                bl_rna=SimpleNamespace(properties=[]),
                texts=[],
                libraries=[],
                images=many_images,
                sounds=[], fonts=[], volumes=[], movieclips=[], cache_files=[], scenes=[],
            ),
            path=SimpleNamespace(abspath=lambda fp, library=None: fp),
        )
        host_vet = worker_host.WorkerHost(
            SimpleNamespace(document_key=lambda: ("s", 1), main_window=lambda: None,
                            _controllers={}, Controller=object, state_directory=lambda: str(self.state)),
            fake_bpy, endpoint=None, part=str(self.root / "main.blend"),
        )
        vet_res = host_vet.vet_source(check_relative=False, source_dir=self.root, state_directory=self.state)
        self.assertTrue(vet_res["vetted_in_worker"])
        self.assertEqual(vet_res["private_assets"], ["images:secret_img"])
        self.assertEqual(vet_res["external_path_count"], 2001)
        self.assertLess(len(json.dumps(vet_res).encode("utf-8")), 4096, "vet_source reply must stay strictly bounded")

        # 3. Delivery-gated recovery: undelivered qualifying read NEVER clears a hold (even after another read delivers).
        barrier = RecoveryBarrier()
        barrier.refused("angelo_set_transform", {"target": "scn:o1", "revision": "r1"},
                        {"error": "stale", "error_code": "STALE_REVISION", "partial_changes_possible": True})
        self.assertIsNotNone(barrier.pending)
        annotated, commit_o1 = barrier.defer_read(
            "angelo_scene_object", {}, {"object": "scn:o1", "name": "Cube"},
        )
        self.assertIn("recovery", annotated)
        # Caller never received o1's read; an unrelated read IS delivered -> o1 is STILL unread!
        _ann2, commit_other = barrier.defer_read(
            "angelo_scene_object", {}, {"object": "scn:o99", "name": "Other"},
        )
        commit_other()
        with self.assertRaises(RefusalError) as ctx_hold:
            barrier.check("angelo_set_transform", {"target": "scn:o1"})
        self.assertEqual(ctx_hold.exception.code, "RECOVERY_REQUIRED")
        # Once o1's read IS delivered, the next edit passes!
        commit_o1()
        self.assertFalse(barrier.check("angelo_set_transform", {"target": "scn:o1"}))

        # 4. Closed request-only hold resets BEFORE handle_call() runs recovery_barrier.check().
        closed_barrier = RecoveryBarrier()
        closed_barrier.refused("angelo_create_cube", {"name": "X"},
                               {"error": "boom", "error_code": "UNKNOWN", "partial_changes_possible": True})
        self.assertTrue(closed_barrier.pending["closed"])
        mock_ctrl = SimpleNamespace(recovery_barrier=closed_barrier)
        external_direct.prepare_controller_recovery(mock_ctrl)
        self.assertIsNone(closed_barrier.pending)

        # 5. Persistent WorkerHost.edit() preserves active target-named recovery holds (open_worker_edit != clear).
        from angelo_agent.controller_external import ExternalRequests

        class MiniWorkerCtrl(ExternalRequests):
            def __init__(self):
                self.busy = False
                self._worker = None
                self._closing = False
                self.document_invalid = False
                self._request_generation = 0
                self._epoch = 1
                self.version = 0
                self.state = {"messages": []}
                self.recovery_barrier = RecoveryBarrier()
                self.recovery_barrier.refused(
                    "angelo_set_transform", {"target": "scn:w1", "revision": "r1"},
                    {"error": "stale", "error_code": "STALE_REVISION", "partial_changes_possible": True},
                )

        mw = MiniWorkerCtrl()
        fence = mw.open_worker_edit()
        self.assertIsNotNone(mw.recovery_barrier.pending, "open_worker_edit must preserve target-named holds")
        with self.assertRaises(RefusalError):
            mw.recovery_barrier.check("angelo_set_transform", {"target": "scn:w1"})
        mw.close_worker_edit(fence)

        # 6. Disconnect DURING save/publish in run_cli is caught inside _publish_staged's verify() callback!
        state_dir = self.state
        disc_pub = angelo_guard_twin.harness(AppRegistry(state_dir).connect, "claude_code")
        disc_pub_out = self.root / "disc_at_publish.blend"

        class DisconnectDuringSaveWorker(FakeWorkerProcess):
            def request(self, op, timeout=60.0, **fields):
                res = super().request(op, timeout=timeout, **fields)
                if op == "save":
                    angelo_guard_twin.harness(AppRegistry(state_dir).disconnect, disc_pub)
                return res

        opts_p = cli_client.parser().parse_args([
            "--state-dir", str(state_dir), "--client", disc_pub,
            "--file", str(self.blend), "--output", str(disc_pub_out),
            "call", "angelo_create_cube", json.dumps({"name": "SaveRace", "size": 1, "location": [0, 0, 0]}),
        ])
        res_p = external_background.run_cli(
            opts_p, cli_client.build_request(opts_p), state_dir, client=disc_pub,
            worker_factory=lambda p, environ=None: DisconnectDuringSaveWorker(p, environ=environ),
        )
        self.assertEqual(res_p["code"], "unavailable", res_p)
        self.assertFalse(disc_pub_out.exists(), "Staged output must NOT publish if app disconnects during save/publish")

        # 7. --in-place batch disconnect after step 1 saved suppresses retry (never same_id_later).
        disc_ip = angelo_guard_twin.harness(AppRegistry(state_dir).connect, "claude_code")
        ip_blend = self.root / "in_place_disc.blend"
        ip_blend.write_bytes(self.blend.read_bytes())

        class DisconnectAfterInPlaceEdit(FakeWorkerProcess):
            def request(self, op, timeout=60.0, **fields):
                res = super().request(op, timeout=timeout, **fields)
                if op == "execute" and fields.get("name") == "angelo_create_cube":
                    angelo_guard_twin.harness(AppRegistry(state_dir).disconnect, disc_ip)
                return res

        opts_ip = cli_client.parser().parse_args([
            "--state-dir", str(state_dir), "--client", disc_ip,
            "--file", str(ip_blend), "--in-place",
            "batch", json.dumps([
                {"tool": "angelo_create_cube", "arguments": {"name": "CommittedIP", "size": 1, "location": [0, 0, 0]}},
                {"tool": "angelo_inspect_scene", "arguments": {}},
            ]),
        ])
        res_ip = external_background.run_cli(
            opts_ip, cli_client.build_request(opts_ip), state_dir, client=disc_ip,
            worker_factory=lambda p, environ=None: DisconnectAfterInPlaceEdit(p, environ=environ),
        )
        self.assertEqual(res_ip["code"], "refused", res_ip)
        self.assertEqual(res_ip["retry"], "never", res_ip)
        self.assertTrue(res_ip["result"]["partial_changes_possible"])
        self.assertEqual(res_ip["result"]["saved_to"], str(ip_blend))

        # 8. Short staging paths (both copied sibling and atomically reserved blank dir) fit under Windows 259-char limit.
        long_dir = Path("/" + "d" * 200)
        long_target = long_dir / ("a" * 50 + ".blend")  # 258 chars (fits with '@' = 259!)
        self.assertLessEqual(len(str(long_target)) + 1, 259)
        stage_file = next(external_background._stage_file_candidates(long_dir))
        self.assertLessEqual(len(str(stage_file)) + 1, 259, f"Staging file path too long: {len(str(stage_file))}")
        stage_dir_cand = next(external_background._stage_dir_candidates(long_dir))
        self.assertLessEqual(len(str(stage_dir_cand / "s.blend")) + 1, 259)

        # 9. Multi-part merge _finish_prepared_merge probes ALL reserved parts on pass 1 (no short-circuiting).
        probed = []
        p1, p2, p3 = self.root / "p1.blend", self.root / "p2.blend", self.root / "p3.blend"
        for pf in (p1, p2, p3):
            pf.write_bytes(b"BLENDER-v500")
        rec1 = {"part": "p1", "name": "P1", "number": 1, "path": p1, "state": "merging",
                "client": SimpleNamespace(alive=lambda: True, layout=None), "in_flight": 0, "merged": False}
        rec2 = {"part": "p2", "name": "P2", "number": 2, "path": p2, "state": "merging",
                "client": SimpleNamespace(alive=lambda: True, layout=None), "in_flight": 0, "merged": False}
        rec3 = {"part": "p3", "name": "P3", "number": 3, "path": p3, "state": "merging",
                "client": SimpleNamespace(alive=lambda: True, layout=None), "in_flight": 0, "merged": False}

        class MiniPartHost(external_parts.PartChannels, external_direct.DirectChannels):
            pass

        fake_host = MiniPartHost()
        fake_host._direct_calls = {}
        fake_host._parts = {"app": {"items": {"p1": rec1, "p2": rec2, "p3": rec3}}}
        fake_host._part_merges = []
        fake_host.env = SimpleNamespace(document_key=lambda: ("doc", 1))
        fake_ctrl = SimpleNamespace(document_invalid=False, awaited_file=None, document=("doc", 1),
                                    turn_running=lambda: False, pending={})
        merge_item = {
            "label": "app", "controller": fake_ctrl, "record": {"done": False, "waiters": []},
            "records": [rec1, rec2, rec3], "validated": {"parts": []},
            "doc_key": ("doc", 1), "doc_digest": "d", "roots": (),
        }

        def fake_count(path):
            probed.append(Path(path).name)
            return worker_part_counts.UNKNOWN

        with patch.object(worker_merge, "part_object_count", side_effect=fake_count):
            fake_host._finish_prepared_merge(merge_item)
        self.assertEqual(probed, ["p1.blend", "p2.blend", "p3.blend"])
        self.assertEqual(len(fake_host._part_merges), 1)

    def test_indirect_library_symlink_vetting(self):
        """Indirect library filepath is already rebased by Blender to main .blend (library=None), never double-rebased."""
        from types import SimpleNamespace
        from host_test_policy import environment_skip
        from angelo_agent import worker_host

        sub_a = self.root / "sub_a"
        sub_b = self.root / "sub_b"
        sub_a.mkdir(exist_ok=True)
        sub_b.mkdir(exist_ok=True)
        real_target = self.root / "real_lib.blend"
        real_target.write_bytes(b"BLENDER-v500")
        symlink_indirect = sub_b / "indirect.blend"
        try:
            symlink_indirect.symlink_to(real_target)
        except OSError as error:
            self.skipTest(environment_skip(f"Symlink creation requires OS privilege: {error}"))

        direct_lib = SimpleNamespace(name="direct.blend", filepath="//sub_a/direct.blend",
                                     parent=None, packed_file=None, is_archive=False)
        indirect_lib = SimpleNamespace(name="indirect.blend", filepath="//sub_b/indirect.blend",
                                       parent=direct_lib, packed_file=None, is_archive=False)

        def fake_abspath(fp, library=None):
            if fp.startswith("//"):
                return str((self.root / "sub_a" / fp[2:]) if library is not None else (self.root / fp[2:]))
            return fp

        fake_bpy = SimpleNamespace(
            data=SimpleNamespace(
                bl_rna=SimpleNamespace(properties=[]), texts=[], libraries=[direct_lib, indirect_lib],
                images=[], sounds=[], fonts=[], volumes=[], movieclips=[], cache_files=[], scenes=[],
            ),
            path=SimpleNamespace(abspath=fake_abspath),
        )
        host_vet = worker_host.WorkerHost(
            SimpleNamespace(document_key=lambda: ("s", 1), main_window=lambda: None,
                            _controllers={}, Controller=object, state_directory=lambda: str(self.state)),
            fake_bpy, endpoint=None, part=str(self.root / "main.blend"),
        )
        vet_res = host_vet.vet_source(check_relative=False, source_dir=self.root, state_directory=self.state)
        self.assertEqual(vet_res["symlink_libraries"], ["indirect.blend"])

    def test_codex_round5_signoff_regressions(self):
        """Pins Round 5 findings: generation-bound deferred credit, delivery-order annotation, evidence
        pruning/release, transport-gated worker credits, deleted-target STALE_REVISION worker reads,
        lane-chat non-direct scope, atomic blank stage dir reservation, and final in-place auth check."""
        from types import SimpleNamespace
        from angelo_agent import cli_client, external_background, worker_host
        from angelo_agent.external_clients import AppRegistry
        from angelo_agent.external_mcp import Server
        from angelo_agent.refusal_codes import RefusalError
        from angelo_agent.request_recovery import RecoveryBarrier

        # 1. Pre-refusal undelivered read polled AFTER a new refusal credits NOTHING and does not advance step.
        b_gen = RecoveryBarrier()
        _ann_pre, commit_pre = b_gen.defer_read("angelo_scene_object", {}, {"object": "scn:o1", "name": "Cube"})
        b_gen.refused("angelo_set_transform", {"target": "scn:o1", "revision": "r1"},
                      {"error": "stale", "error_code": "STALE_REVISION", "partial_changes_possible": True})
        step_before = b_gen.steps
        commit_pre()
        self.assertEqual(b_gen.steps, step_before, "Pre-refusal read must not advance step")
        self.assertEqual(commit_pre.retained_bytes, 0, "Committed hook must release retained evidence")
        with self.assertRaises(RefusalError) as ctx_stale:
            b_gen.check("angelo_set_transform", {"target": "scn:o1"})
        self.assertEqual(ctx_stale.exception.code, "RECOVERY_REQUIRED")

        # 2. Delivery-order annotation: two held targets read before either is polled -> second delivered carries changes.
        b_ord = RecoveryBarrier()
        before_rec1 = {"revision": "r1", "fields": {"location": "h1"}, "values": {"location": [0, 0, 0]}, "bytes": 32}
        before_rec2 = {"revision": "r2", "fields": {"location": "h2"}, "values": {"location": [1, 0, 0]}, "bytes": 32}
        after_rec1 = {"revision": "r1b", "fields": {"location": "h1b"}, "values": {"location": [0, 0, 1]}, "bytes": 32}
        after_rec2 = {"revision": "r2b", "fields": {"location": "h2b"}, "values": {"location": [1, 0, 2]}, "bytes": 32}
        b_ord.observe({"scn:o1": before_rec1, "scn:o2": before_rec2})
        b_ord.refused("angelo_scene_program",
                      {"write_set": [{"handle": "scn:o1", "revision": "r1"}, {"handle": "scn:o2", "revision": "r2"}]},
                      {"error": "partial", "error_code": "STALE_REVISION", "partial_changes_possible": True})
        # Also include 50 unshown records to verify pruning keeps ONLY shown targets!
        noisy = {f"scn:noise{i}": before_rec1 for i in range(50)}
        noisy["scn:o1"] = after_rec1
        _a1, c1 = b_ord.defer_read("angelo_scene_object", noisy, {"object": "scn:o1", "name": "A"})
        _a2, c2 = b_ord.defer_read("angelo_scene_object", {"scn:o2": after_rec2}, {"object": "scn:o2", "name": "B"})
        self.assertLess(c1.retained_bytes, 1024, "Unshown search records must be pruned from deferred evidence")
        r1_out = c1.annotate({"object": "scn:o1", "name": "A"})
        self.assertEqual(r1_out["recovery"]["read"], ["scn:o2"])
        c1()
        r2_out = c2.annotate({"object": "scn:o2", "name": "B"})
        self.assertIn("changes", r2_out["recovery"], f"Completing read must carry changes: {r2_out}")
        self.assertEqual(len(r2_out["recovery"]["changes"]), 2)
        c2()
        self.assertFalse(b_ord.check("angelo_set_transform", {"target": "scn:o1"}))

        # 3. WorkerHost: direct read returns credit_token (does NOT credit on handle!), deleted-target STALE_REVISION
        #    RefusalError also returns credit_token; only op='credit_read' clears the hold.
        barrier_w = RecoveryBarrier()
        barrier_w.refused("angelo_set_transform", {"target": "scn:gone1", "revision": "r1"},
                          {"error": "stale", "error_code": "STALE_REVISION", "partial_changes_possible": True})
        fake_shadow = SimpleNamespace(
            state={"id": "s1"}, references=None, recovery_barrier=barrier_w,
            open_external_read=lambda: "lane_fence", close_external_read=lambda f: None,
            open_worker_edit=lambda: "direct_fence", close_worker_edit=lambda f: None,
        )

        class RaisingExec:
            def execute(self, name, args):
                raise RefusalError("deleted", code="STALE_REVISION", details={"handles": ["scn:gone1"]})

        wh = worker_host.WorkerHost(
            SimpleNamespace(document_key=lambda: ("d", 1), main_window=lambda: None,
                            _controllers={}, Controller=object, state_directory=lambda: str(self.state)),
            None, endpoint=None, part=str(self.blend),
        )
        wh.shadow = lambda _s: fake_shadow
        wh.executor = lambda _s: RaisingExec()
        ans = wh.handle({"op": "execute", "session": "s1", "name": "angelo_scene_object",
                         "arguments": {"object": "scn:gone1"}, "direct": True})
        tok = ans.get("recovery_credit_token")
        self.assertTrue(tok, f"Deleted-target worker read must return recovery_credit_token: {ans}")
        # Hold STILL blocks edits before caller-facing delivery confirms credit_read!
        with self.assertRaises(RefusalError):
            barrier_w.check("angelo_set_transform", {"target": "scn:gone1"})
        # Confirming delivery clears the gone target!
        wh.handle({"op": "credit_read", "tokens": [tok]})
        self.assertFalse(barrier_w.check("angelo_set_transform", {"target": "scn:gone1"}))

        # 4. Atomic blank staging dir reservation creates distinct 0o700 directories; cleanup verifies dir identity
        #    and NEVER deletes a replaced foreign directory; 246/247-char Windows folders still fit <= 259 with '@'.
        d1, f1, id1 = external_background._reserve_stage_dir(self.root)
        d2, f2, id2 = external_background._reserve_stage_dir(self.root)
        try:
            self.assertNotEqual(d1, d2)
            self.assertTrue(d1.is_dir() and d2.is_dir())
            self.assertEqual(f1.name, "a.blend")
            self.assertEqual(f2.name, "a.blend")
        finally:
            external_background._cleanup_stage(f1, d1, dir_identity=id1)
            external_background._cleanup_stage(f2, d2, dir_identity=id2)
        self.assertFalse(d1.exists() or d2.exists())

        # Replaced foreign directory at d3's path (original renamed aside so id3's inode stays live,
        # sentinel placed AT the exact staged filename a.blend!) must NOT be deleted!
        d3, f3, id3 = external_background._reserve_stage_dir(self.root)
        d3_orig = self.root / "d3_kept_inode"
        d3.rename(d3_orig)
        d3.mkdir()
        precious_staged = d3 / "a.blend"
        precious_staged.write_bytes(b"FOREIGN_STAGED_SENTINEL")
        external_background._cleanup_stage(f3, d3, dir_identity=id3)
        self.assertTrue(precious_staged.is_file() and precious_staged.read_bytes() == b"FOREIGN_STAGED_SENTINEL",
                        "Replaced directory and its a.blend sentinel must survive stale-inode cleanup")
        precious_staged.unlink()
        d3.rmdir()
        d3_orig.rmdir()

        for folder_len in (246, 247):
            deep_dir = Path("/" + "x" * (folder_len - 1))
            self.assertEqual(len(str(deep_dir)), folder_len)
            cand_dir = next(external_background._stage_dir_candidates(deep_dir))
            self.assertLessEqual(len(str(cand_dir / "a.blend")) + 1, 259, f"folder_len={folder_len}")

        # 4b. BOTH direct-controller AND worker deferred reads (default require_complete_report=True)
        #     refuse to complete a hold if neither reply actually carried recovery.changes (e.g. B annotated
        #     before A's delivery hook drained); a subsequent fresh read carries changes and unlocks edits.
        b_wk = RecoveryBarrier()
        b_wk.refused("angelo_scene_program",
                     {"write_set": [{"handle": "scn:w1", "revision": "r1"}, {"handle": "scn:w2", "revision": "r2"}]},
                     {"error": "partial", "error_code": "STALE_REVISION", "partial_changes_possible": True})
        _w1, cw1 = b_wk.defer_read("angelo_scene_object", {}, {"object": "scn:w1", "name": "W1"})
        _w2, cw2 = b_wk.defer_read("angelo_scene_object", {}, {"object": "scn:w2", "name": "W2"})
        # Annotate B BEFORE A's hook drains (so neither reply carries recovery.changes):
        rep_a = cw1.annotate({"object": "scn:w1", "name": "W1"})
        rep_b = cw2.annotate({"object": "scn:w2", "name": "W2"})
        self.assertNotIn("changes", rep_a.get("recovery") or {})
        self.assertNotIn("changes", rep_b.get("recovery") or {})
        cw1(cw1.annotate.last_complete)
        cw2(cw2.annotate.last_complete)  # Must NOT close the hold because neither reply carried recovery.changes!
        with self.assertRaises(RefusalError):
            b_wk.check("angelo_set_transform", {"target": "scn:w1"})
        # A fresh read of w2 AFTER w1 is credited carries recovery.changes and closes the hold!
        w2_fresh, cw2_fresh = b_wk.defer_read("angelo_scene_object", {}, {"object": "scn:w2", "name": "W2"})
        self.assertIn("changes", w2_fresh["recovery"])
        cw2_fresh()
        self.assertFalse(b_wk.check("angelo_set_transform", {"target": "scn:w1"}))

        # 4c. Batched angelo_scene_object(objects=[...]) retains baselines for all returned rows in defer_read.
        b_bat = RecoveryBarrier()
        rec_a = {"revision": "ra1", "fields": {"location": "ha"}, "values": {"location": [0, 0, 0]}, "bytes": 32}
        rec_b = {"revision": "rb1", "fields": {"location": "hb"}, "values": {"location": [2, 0, 0]}, "bytes": 32}
        _ab, cb = b_bat.defer_read(
            "angelo_scene_object", {"scn:a": rec_a, "scn:b": rec_b},
            {"objects": [{"object": "scn:a", "name": "A"}, {"object": "scn:b", "name": "B"}]},
        )
        cb()
        self.assertIn(("scn:a", "ra1"), b_bat.records)
        self.assertIn(("scn:b", "rb1"), b_bat.records)

        # 4d. Evicted direct receipt does not double-subtract evidence bytes; delivery-refreshed annotation is
        #     redacted and persisted for idempotent replay!
        from collections import OrderedDict
        from angelo_agent import external_direct

        class MiniCacheHost(external_direct.DirectChannels):
            pass

        ch = MiniCacheHost()
        ch._direct_calls = OrderedDict()
        ch._direct_evicted = OrderedDict()
        ch._direct_cache_bytes = 0
        rec_ev = {"label": "app", "call_id": "c1", "done": False, "waiters": [], "table": None, "controller": None}
        ch._remember_direct(("app", "c1"), rec_ev)
        p_fn = lambda: None
        p_fn.retained_bytes = 2000
        ch._finish_direct_record(rec_ev, {"code": "ok", "message": "ok", "result": {"k": "v"}}, promote=p_fn)
        on_del = rec_ev["response"]["on_delivered"]
        ch._evict_key(("app", "c1"))
        self.assertEqual(ch._direct_cache_bytes, 0)
        on_del()
        ch._drain_direct_promotions()
        self.assertEqual(ch._direct_cache_bytes, 0, "Evicted receipt must not underflow/double-subtract cache bytes")

        # Redaction + replay persistence of delivery-refreshed annotation:
        rec_rp = {"label": "app", "call_id": "c2", "done": False, "waiters": [], "table": None,
                  "controller": SimpleNamespace(redact=lambda s: s.replace("SECRET_KEY", "[REDACTED]"))}
        ch._remember_direct(("app", "c2"), rec_rp)
        ch._finish_direct_record(
            rec_rp, {"code": "ok", "message": "ok", "result": {"object": "o1", "recovery": {"read": ["o2"]}}},
            promote=lambda: None,
            annotate=lambda base, table=None: dict(base, recovery={"changes": [{"after": "SECRET_KEY"}]}),
        )
        delivered = ch._prepare_delivery_response(rec_rp)
        self.assertEqual(delivered["result"]["recovery"]["changes"][0]["after"], "[REDACTED]")
        delivered["on_delivered"]()
        ch._drain_direct_promotions()
        replayed = ch._prepare_delivery_response(rec_rp)
        self.assertEqual(replayed["result"]["recovery"]["changes"][0]["after"], "[REDACTED]")

        # 5. Final --in-place save rechecks authorization (disconnect during last call refuses save with retry='never').
        state_dir = self.state
        disc_last = angelo_guard_twin.harness(AppRegistry(state_dir).connect, "claude_code")
        ip_last = self.root / "in_place_last_disc.blend"
        ip_last.write_bytes(self.blend.read_bytes())

        class DisconnectDuringLastInPlace(FakeWorkerProcess):
            save_called = False

            def request(self, op, timeout=60.0, **fields):
                if op == "save":
                    DisconnectDuringLastInPlace.save_called = True
                res = super().request(op, timeout=timeout, **fields)
                if op == "execute" and fields.get("name") == "angelo_create_cube":
                    angelo_guard_twin.harness(AppRegistry(state_dir).disconnect, disc_last)
                return res

        opts_last = cli_client.parser().parse_args([
            "--state-dir", str(state_dir), "--client", disc_last,
            "--file", str(ip_last), "--in-place",
            "call", "angelo_create_cube", json.dumps({"name": "LastStep", "size": 1, "location": [0, 0, 0]}),
        ])
        res_last = external_background.run_cli(
            opts_last, cli_client.build_request(opts_last), state_dir, client=disc_last,
            worker_factory=lambda p, environ=None: DisconnectDuringLastInPlace(p, environ=environ),
        )
        self.assertFalse(DisconnectDuringLastInPlace.save_called, "Final in-place save must NOT run after disconnect")
        self.assertEqual(res_last["code"], "refused", res_last)
        self.assertEqual(res_last["retry"], "never", res_last)
        self.assertTrue(res_last["result"]["partial_changes_possible"])

        # 6. Canceled background MCP read drops delivery hook without crediting the worker!
        name_c = angelo_guard_twin.harness(AppRegistry(state_dir).connect, "claude_code")
        srv_c = Server(name_c, state_dir, stdout=io.StringIO())
        delivered_flags = []

        class FakeSessionWithHook:
            def call(self, name, arguments, *, deliver_out=None):
                if deliver_out is not None:
                    deliver_out.append(lambda: delivered_flags.append(name))
                return {"code": "ok", "message": "ok", "result": {"ok": True}}

        srv_c._background_session = FakeSessionWithHook()
        # Cancel request id 99 BEFORE _call sends it -> hook must NOT fire!
        srv_c._cancelled.add(json.dumps(99))
        srv_c._call(99, {"name": "angelo_inspect_scene", "arguments": {}})
        self.assertEqual(delivered_flags, [], "Canceled MCP background read must NOT fire delivery hook")
        # Non-canceled request id 100 -> sends and fires delivery hook!
        srv_c._call(100, {"name": "angelo_inspect_scene", "arguments": {}})
        self.assertEqual(delivered_flags, ["angelo_inspect_scene"])

    def test_batch_defers_intermediate_saves_and_parallel_merge_saves_concurrently(self):
        """Staged and multi-edit --in-place batches defer intermediate saves, and multi-part merge saves concurrently."""
        # 1. Staged batch passes defer_save=True on all edit steps and flushes once via op='save'.
        staged_workers = []

        class DeferTrackingWorker(FakeWorkerProcess):
            def request(self, op, timeout=60.0, **fields):
                res = super().request(op, timeout=timeout, **fields)
                if op == "execute" and fields.get("defer_save"):
                    res["saved"] = None
                elif op == "execute" and fields.get("name") == "angelo_create_cube":
                    res["saved"] = str(self.part)
                return res

        batch_out = self.root / "defer_staged.blend"
        opts = cli_client.parser().parse_args([
            "--state-dir", str(self.state), "--file", str(self.blend), "--output", str(batch_out),
            "batch", json.dumps([
                {"tool": "angelo_create_cube", "arguments": {"name": "A", "size": 1, "location": [0, 0, 0]}},
                {"tool": "angelo_create_cube", "arguments": {"name": "B", "size": 1, "location": [2, 0, 0]}},
                {"tool": "angelo_create_cube", "arguments": {"name": "C", "size": 1, "location": [4, 0, 0]}},
            ]),
        ])
        res = external_background.run_cli(
            opts, cli_client.build_request(opts), self.state,
            worker_factory=lambda p, environ=None: (staged_workers.append(DeferTrackingWorker(p, environ=environ))
                                                    or staged_workers[-1]),
        )
        self.assertEqual(res["code"], "ok", res)
        exec_calls = [f for op, f in staged_workers[0].calls if op == "execute"]
        self.assertEqual([bool(f.get("defer_save")) for f in exec_calls], [True, True, True])
        save_calls = [f for op, f in staged_workers[0].calls if op == "save"]
        self.assertEqual(len(save_calls), 1)
        self.assertTrue(batch_out.is_file())

        # 2. Multi-edit --in-place batch defers intermediate edits and saves on the final edit step.
        ip_workers = []
        ip_blend = self.root / "defer_inplace.blend"
        ip_blend.write_bytes(self.blend.read_bytes())
        opts_ip = cli_client.parser().parse_args([
            "--state-dir", str(self.state), "--file", str(ip_blend), "--in-place",
            "batch", json.dumps([
                {"tool": "angelo_create_cube", "arguments": {"name": "A", "size": 1, "location": [0, 0, 0]}},
                {"tool": "angelo_create_cube", "arguments": {"name": "B", "size": 1, "location": [2, 0, 0]}},
                {"tool": "angelo_inspect_scene", "arguments": {}},
            ]),
        ])
        res_ip = external_background.run_cli(
            opts_ip, cli_client.build_request(opts_ip), self.state,
            worker_factory=lambda p, environ=None: (ip_workers.append(DeferTrackingWorker(p, environ=environ))
                                                    or ip_workers[-1]),
        )
        self.assertEqual(res_ip["code"], "ok", res_ip)
        ip_execs = [(f.get("name"), bool(f.get("defer_save"))) for op, f in ip_workers[0].calls if op == "execute"]
        self.assertEqual(ip_execs, [
            ("angelo_create_cube", True),
            ("angelo_create_cube", False),
            ("angelo_inspect_scene", False),
        ])

        # 3. Multi-part prepare_saves flushes saves across all merging parts concurrently (2-party barrier).
        save_barrier = threading.Barrier(2)

        class BarrierSaveClient:
            def __init__(self, path):
                self.path = path
                self.layout = {"objects": ["M"], "collections": [], "size": [1, 1, 1], "bounds": [[0, 0, 0], [1, 1, 1]]}
                self.busy = False
                self.saved = 0

            def alive(self):
                return True

            def save(self, *, if_dirty=False):
                save_barrier.wait(timeout=CAP_S)
                self.saved += 1
                self.path.write_bytes(b"BLENDER-v500")
                return str(self.path)

        from types import SimpleNamespace
        p1, p2 = self.root / "par_save_1.blend", self.root / "par_save_2.blend"
        c1, c2 = BarrierSaveClient(p1), BarrierSaveClient(p2)
        rec1 = {"part": "p1", "name": "P1", "number": 1, "path": p1, "state": "ready",
                "client": c1, "in_flight": 0, "merged": False, "document_key": ("doc", 1)}
        rec2 = {"part": "p2", "name": "P2", "number": 2, "path": p2, "state": "ready",
                "client": c2, "in_flight": 0, "merged": False, "document_key": ("doc", 1)}

        class MiniMergeHost(external_parts.PartChannels, external_direct.DirectChannels):
            pass

        host = MiniMergeHost()
        host._parts = {"app": {"items": {"p1": rec1, "p2": rec2}}}
        host._direct_calls = {}
        host._owned = {}
        host._policy = Policy()
        host._snapshot = {"document": "d"}
        ctrl = SimpleNamespace(
            state={"id": "c-par-save", "options": {"approval": "AUTO_BOUNDED"}},
            turn_running=lambda: False, pending={}, document_invalid=False, awaited_file=None, document=("doc", 1),
        )
        host.conversation = lambda label, create=True: ctrl
        host.env = SimpleNamespace(
            document_key=lambda: ("doc", 1),
            private_roots=lambda: (),
            merge_parts=lambda *a, **kw: {"success": True},
        )
        host._part_edit_refusal = lambda c, what: None
        host._park_or_reply = lambda work, record, wait: None
        work = SimpleNamespace(client=SimpleNamespace(label="app"), payload={"id": "merge-par-1"})
        host._part_merge(work, {"parts": [{"part": "p1"}, {"part": "p2"}]}, key=("app", "merge-par-1"), digest="h", wait=0)
        deadline = time.monotonic() + CAP_S
        while not getattr(host, "_part_merges", None) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(getattr(host, "_part_merges", [])), 1, "Both part saves must pass barrier concurrently")
        self.assertEqual((c1.saved, c2.saved), (1, 1))

    def test_warm_cli_daemon_pool_reuses_workers_and_resets_idle(self):
        """WarmWorkerPool & BackgroundDaemon reuse pre-booted workers via switch_part/reset_idle without
        respawning, and cli_client parses daemon subcommands and --daemon/--no-daemon flags."""
        from angelo_agent import cli_client, external_background_daemon as bg_daemon

        # 1. CLI parser supports daemon start/status/stop/serve and --daemon / --no-daemon flags.
        p = cli_client.parser()
        o_start = p.parse_args(["daemon", "start", "--workers", "4", "--idle-seconds", "90"])
        self.assertEqual(cli_client.build_request(o_start), {
            "command": "daemon", "args": {"action": "start", "workers": 4, "idle_seconds": 90.0},
        })
        o_call = p.parse_args(["--file", str(self.blend), "--daemon", "call", "angelo_inspect_scene"])
        self.assertTrue(o_call.daemon)
        self.assertFalse(o_call.no_daemon)
        o_no = p.parse_args(["--file", str(self.blend), "--no-daemon", "call", "angelo_inspect_scene"])
        self.assertTrue(o_no.no_daemon)

        # 2. WarmWorkerPool pre-warms, switches part on checkout, resets idle on release, and reuses 1 process.
        spawned = []

        class SwitchableFakeWorker(FakeWorkerProcess):
            def __init__(self, path, environ=None):
                super().__init__(path, environ=environ)
                self.switches = []
                self.resets = 0
                spawned.append(self)

            def request(self, op, timeout=60.0, **fields):
                if op == "switch_part":
                    self.path = Path(fields["part"])
                    self.switches.append(str(self.path))
                    return {"value": str(self.path), "layout": {"objects": ["Cube"], "revision": 0}}
                if op == "reset_idle":
                    self.resets += 1
                    return {"ok": True}
                return super().request(op, timeout=timeout, **fields)

        daemon = bg_daemon.BackgroundDaemon(
            self.state, workers=1, idle_seconds=60.0,
            worker_factory=lambda path, environ=None: SwitchableFakeWorker(path, environ=environ),
        )
        try:
            # Wait for the single pre-warmed worker to become ready.
            deadline = time.monotonic() + CAP_S
            while daemon.pool.stats()["warm_ready"] < 1 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(spawned), 1)

            # Dispatch 3 consecutive run_file calls through BackgroundDaemon._dispatch (no socket needed).
            for i in range(3):
                out_path = self.root / f"daemon_out_{i}.blend"
                env, stop_after = daemon._dispatch({
                    "op": "run_file",
                    "options": {"blend_file": str(self.blend), "output": str(out_path), "in_place": False},
                    "request": {"command": "call", "args": {
                        "tool": "angelo_create_cube",
                        "arguments": {"name": f"D{i}", "size": 1, "location": [i, 0, 0]},
                        "id": f"d-{i}", "wait": 25.0,
                    }},
                    "client": None,
                })
                self.assertFalse(stop_after)
                self.assertEqual(env["code"], "ok", env)
                self.assertTrue(out_path.is_file())

            # All 3 requests reused the single pre-warmed worker (3 switches, 3 idle resets, 1 spawn!).
            self.assertEqual(len(spawned), 1)
            self.assertEqual(len(spawned[0].switches), 3)
            self.assertEqual(spawned[0].resets, 3)

            st_env, _ = daemon._dispatch({"op": "status"})
            self.assertTrue(st_env["ok"])
            self.assertEqual(st_env["result"]["requests_served"], 3)
            self.assertEqual(st_env["result"]["warm_ready"], 1)
            self.assertEqual(st_env["result"]["busy"], 0)
            self.assertEqual(st_env["result"]["active_requests"], 0)

            # stop_if_idle refuses when another request is active or a worker is warming, then atomically drains.
            daemon._active_requests = 2
            busy_env, busy_stop = daemon._dispatch({"op": "stop_if_idle"})
            self.assertTrue(busy_env["ok"] and not busy_stop and busy_env["result"]["busy"])

            daemon._active_requests = 1
            daemon.pool._warming = 1
            warm_env, warm_stop = daemon._dispatch({"op": "stop_if_idle"})
            self.assertTrue(warm_env["ok"] and not warm_stop and warm_env["result"]["busy"])
            daemon.pool._warming = 0

            idle_env, idle_stop = daemon._dispatch({"op": "stop_if_idle"})
            self.assertTrue(idle_env["ok"] and idle_stop and idle_env["result"]["stopping"])
            # Once draining, new run_file calls are refused cleanly before touching any worker.
            drained_env, _ = daemon._dispatch({
                "op": "run_file",
                "options": {"blend_file": str(self.blend), "output": None, "in_place": False},
                "request": {"command": "call", "args": {"tool": "angelo_inspect_scene"}},
            })
            self.assertEqual(drained_env["code"], "unavailable")

            # Missing endpoint -> absent; stale dead PID -> stale; unknown/replacement/permission-error -> alive; exited -> stopped.
            self.assertEqual(bg_daemon.daemon_stop_if_idle_status(self.root / "no-daemon-state"), "absent")
            fake_ep = bg_daemon.endpoint_path_for(self.root / "stub-daemon-state")
            fake_ep.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(fake_ep.parent, 0o700)
            addr = ({"pipe": r"\\.\pipe\angelo-cli-" + "0" * 32}
                    if sys.platform == "win32" else {"socket": "/tmp/fake-angelo.sock"})
            fake_ep.write_text(json.dumps({
                "cli_protocol": bg_daemon.protocol.CLI_PROTOCOL, **addr,
                "pid": 9999999, "instance": "dead1", "token": "a" * 64,
            }))
            os.chmod(fake_ep, 0o600)
            if bg_daemon.protocol.windows_private.WINDOWS:
                bg_daemon.protocol.windows_private.make_private(fake_ep, directory=False)
            with mock.patch.object(bg_daemon, "request_daemon", return_value=None), \
                    mock.patch.object(bg_daemon, "process_liveness", return_value="dead"):
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(self.root / "stub-daemon-state", wait_seconds=0.06), "stale")
            with mock.patch.object(bg_daemon, "request_daemon", return_value=None), \
                    mock.patch.object(bg_daemon, "process_liveness", return_value="unknown"):
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(self.root / "stub-daemon-state", wait_seconds=0.06), "alive")
            with mock.patch.object(bg_daemon, "daemon_endpoint_state", return_value="blocked"):
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(self.root / "stub-daemon-state", wait_seconds=0.06), "alive")
            with mock.patch.object(bg_daemon, "request_daemon", return_value={"ok": True, "result": {"busy": True}}):
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(self.root / "stub-daemon-state", wait_seconds=0.06), "busy")
            with mock.patch.object(bg_daemon, "request_daemon", return_value={"ok": True, "result": {"stopping": True, "pid": 9999999}}), \
                    mock.patch.object(bg_daemon, "process_liveness", return_value="alive"):
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(self.root / "stub-daemon-state", wait_seconds=0.06), "alive")
            with mock.patch.object(bg_daemon, "request_daemon", return_value={"ok": True, "result": {"stopping": True, "pid": 9999999}}), \
                    mock.patch.object(bg_daemon, "process_liveness", return_value="unknown"):
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(self.root / "stub-daemon-state", wait_seconds=0.06), "alive")
            with mock.patch.object(bg_daemon, "request_daemon", return_value={"ok": True, "result": {"stopping": True}}):
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(self.root / "stub-daemon-state", wait_seconds=0.06), "alive")
            # Replacement daemon publishes a new instance while old PID exits -> must fail closed as alive.
            def _replace_ep(*_a, **_kw):
                fake_ep.write_text(json.dumps({
                    "cli_protocol": bg_daemon.protocol.CLI_PROTOCOL, **addr,
                    "pid": 8888888, "instance": "replacement2", "token": "b" * 64,
                }))
                os.chmod(fake_ep, 0o600)
                if bg_daemon.protocol.windows_private.WINDOWS:
                    bg_daemon.protocol.windows_private.make_private(fake_ep, directory=False)
                return {"ok": True, "result": {"stopping": True, "pid": 9999999}}
            with mock.patch.object(bg_daemon, "request_daemon", side_effect=_replace_ep), \
                    mock.patch.object(bg_daemon, "process_liveness", return_value="dead"):
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(self.root / "stub-daemon-state", wait_seconds=0.06), "alive")
            fake_ep.write_text(json.dumps({
                "cli_protocol": bg_daemon.protocol.CLI_PROTOCOL, **addr,
                "pid": 9999999, "instance": "dead1", "token": "a" * 64,
            }))
            os.chmod(fake_ep, 0o600)
            if bg_daemon.protocol.windows_private.WINDOWS:
                bg_daemon.protocol.windows_private.make_private(fake_ep, directory=False)
            with mock.patch.object(bg_daemon, "request_daemon", return_value={"ok": True, "result": {"stopping": True, "pid": 9999999}}), \
                    mock.patch.object(bg_daemon, "process_liveness", return_value="dead"):
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(self.root / "stub-daemon-state", wait_seconds=0.06), "stopped")
                self.assertTrue(bg_daemon.daemon_stop_if_idle(self.root / "stub-daemon-state", wait_seconds=0.06))

            # Windows process_liveness distinguishes ERROR_INVALID_PARAMETER (87 -> dead) from access/unknown errors.
            from angelo_agent import engine_link_protocol
            import ctypes as _ct
            for err_code, expected_state in ((87, "dead"), (5, "alive"), (1314, "unknown")):
                fake_k32 = mock.Mock()
                fake_k32.OpenProcess.return_value = 0
                with mock.patch.object(engine_link_protocol.sys, "platform", "win32"), \
                        mock.patch.object(_ct, "WinDLL", create=True, return_value=fake_k32), \
                        mock.patch.object(_ct, "get_last_error", create=True, return_value=err_code):
                    self.assertEqual(engine_link_protocol.process_liveness(4242), expected_state)

            # WarmWorkerPool.acquire() rejects a fresh worker whose startup completes after close().
            import threading as _th
            started_evt, release_evt, stopped_workers = _th.Event(), _th.Event(), []
            class _SlowWorker:
                def __init__(self, path, environ=None): self.part, self.ready = path, None
                def start(self):
                    started_evt.set()
                    release_evt.wait(2.0)
                def alive(self): return True
                def stop(self): stopped_workers.append(self)
            closing_pool = bg_daemon.WarmWorkerPool(target_warm=1, eager_warm=False, worker_factory=_SlowWorker)
            err_box = []
            def _do_acq():
                try: closing_pool.acquire(self.blend)
                except Exception as exc: err_box.append(exc)
            t = _th.Thread(target=_do_acq)
            t.start()
            self.assertTrue(started_evt.wait(2.0))
            closing_pool.close()
            release_evt.set()
            t.join(2.0)
            self.assertEqual(len(stopped_workers), 1)
            self.assertEqual(closing_pool.stats()["busy"], 0)
            self.assertEqual(len(err_box), 1)

            # Reused worker raising WorkerUnavailable during concurrent close() must still stop candidate and release busy.
            reused_stops = []
            class _FailingReuseWorker:
                def __init__(self, path, environ=None): self.part, self.ready = path, None
                def alive(self): return True
                def request(self, op, timeout=None, **kw):
                    reuse_pool.close()
                    raise bg_daemon.external_background_pool.worker_process.WorkerUnavailable("shutting down", sent=False) if hasattr(bg_daemon, "external_background_pool") else __import__("angelo_agent.worker_process", fromlist=["WorkerUnavailable"]).WorkerUnavailable("shutting down", sent=False)
                def stop(self): reused_stops.append(self)
            reuse_pool = bg_daemon.WarmWorkerPool(target_warm=1, eager_warm=False)
            reuse_pool._idle.append((_FailingReuseWorker(self.blend), time.monotonic()))
            with self.assertRaises(Exception):
                reuse_pool.acquire(self.blend)
            self.assertEqual(len(reused_stops), 1)
            self.assertEqual(reuse_pool.stats()["busy"], 0)

            # Replacement PID answering stop_if_idle while original endpoint PID stays alive must fail closed as alive,
            # and tracked PID remains blocking even after the endpoint file is removed.
            race_state = self.root / "race-daemon-state"
            race_ep = bg_daemon.endpoint_path_for(race_state)
            race_ep.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(race_ep.parent, 0o700)
            race_ep.write_text(json.dumps({
                "cli_protocol": bg_daemon.protocol.CLI_PROTOCOL, **addr,
                "pid": 9999991, "instance": "orig1", "token": "c" * 64,
            }))
            os.chmod(race_ep, 0o600)
            if bg_daemon.protocol.windows_private.WINDOWS:
                bg_daemon.protocol.windows_private.make_private(race_ep, directory=False)
            def _swap_and_delete(*_a, **_kw):
                race_ep.unlink(missing_ok=True)
                return {"ok": True, "result": {"stopping": True, "pid": 9999992}}
            live_map = {9999991: "alive", 9999992: "dead"}
            with mock.patch.object(bg_daemon, "request_daemon", side_effect=_swap_and_delete), \
                    mock.patch.object(bg_daemon, "process_liveness", side_effect=lambda p: live_map.get(p, "dead")):
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(race_state, wait_seconds=0.06), "alive")
                # Even though endpoint file was removed, tracked original PID 9999991 still blocks a second restart!
                self.assertTrue(bg_daemon.daemon_blocking_update(race_state))
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(race_state, wait_seconds=0.06), "alive")
                live_map[9999991] = "dead"
                self.assertFalse(bg_daemon.daemon_blocking_update(race_state))
                self.assertEqual(bg_daemon.daemon_stop_if_idle_status(race_state, wait_seconds=0.06), "absent")

            # Concurrent live_tracked_pids probe must not lose a PID registered while the probe ran.
            conc_state = self.root / "concurrent-tracked-state"
            bg_daemon.track_daemon_pid(conc_state, 575001)
            probe_entered, probe_release = _th.Event(), _th.Event()
            conc_live = {575001: "dead", 575002: "alive"}
            def _slow_probe(pid):
                if pid == 575001:
                    probe_entered.set()
                    probe_release.wait(2.0)
                return conc_live.get(pid, "dead")
            out_box = []
            t_probe = _th.Thread(target=lambda: out_box.append(bg_daemon._live_tracked_pids(conc_state, liveness=_slow_probe)))
            t_probe.start()
            self.assertTrue(probe_entered.wait(2.0))
            bg_daemon.track_daemon_pid(conc_state, 575002)
            probe_release.set()
            t_probe.join(2.0)
            self.assertEqual(out_box, [{575002}], "concurrent PID 575002 must survive delayed pruning of 575001")
            with mock.patch.object(bg_daemon, "process_liveness", side_effect=lambda p: conc_live.get(p, "dead")):
                self.assertTrue(bg_daemon.daemon_blocking_update(conc_state))
                conc_live[575002] = "dead"
                self.assertFalse(bg_daemon.daemon_blocking_update(conc_state))

            # PipeListener.close() transfers deferred event cleanup to a delayed returning waiter (no premature close or leak).
            from angelo_agent import cli_pipe_windows
            import types as _types
            wait_entered, wait_release, closed_handles = _th.Event(), _th.Event(), []
            fake_k32 = mock.Mock()
            fake_k32.WaitForSingleObject.side_effect = lambda ev, _ms: (wait_entered.set(), wait_release.wait(2.0), 0)[2]
            fake_k32.CancelIoEx.return_value = 1
            fake_k32.GetOverlappedResult.return_value = 1
            fake_k32.CloseHandle.side_effect = lambda h: closed_handles.append(h) or 1
            fake_wintypes = _types.SimpleNamespace(DWORD=lambda: mock.Mock())
            pl = cli_pipe_windows.PipeListener(r"\\.\pipe\angelo-cli-" + "0" * 32, 4)
            pl._pending = (101, 202, mock.Mock(), False)
            def _run_acc():
                try: pl.accept()
                except OSError: pass
            with mock.patch.object(cli_pipe_windows, "_api", return_value=(fake_k32, None, fake_wintypes)), \
                    mock.patch.object(cli_pipe_windows.ctypes, "byref", side_effect=lambda x: x):
                t_acc = _th.Thread(target=_run_acc)
                t_acc.start()
                self.assertTrue(wait_entered.wait(2.0))
                # Force immediate timeout inside close() so event 202 is deferred to returning waiter.
                real_mono = cli_pipe_windows.time.monotonic
                calls = [0]
                def _fast_timeout():
                    calls[0] += 1
                    return 0.0 if calls[0] == 1 else 10.0
                with mock.patch.object(cli_pipe_windows.time, "monotonic", side_effect=_fast_timeout):
                    pl.close()
                self.assertNotIn(202, closed_handles, "event must never close while waiter is active")
                wait_release.set()
                t_acc.join(2.0)
                self.assertEqual(closed_handles.count(202), 1, "returning waiter must close deferred event once")

            # Round 8 P2-4: PipeConnection.close() during stalled recv() cancels I/O without closing handles mid-wait
            # or passing None to GetOverlappedResult, and BackgroundDaemon.stop() shuts down active connections.
            pc_wait_entered, pc_wait_release = _th.Event(), _th.Event()
            pc_closed, pc_canceled, pc_overlapped_handles = [], [], []
            pc_k32 = mock.Mock()
            pc_k32.CreateEventW.return_value = 404
            pc_k32.ReadFile.return_value = 0
            pc_k32.WaitForSingleObject.side_effect = lambda ev, _ms: (pc_wait_entered.set(), pc_wait_release.wait(2.0), 0)[2]
            pc_k32.CancelIoEx.side_effect = lambda h, _ov: pc_canceled.append(h) or 1
            pc_k32.GetOverlappedResult.side_effect = lambda h, _ov, _done, _w: pc_overlapped_handles.append(h) or 0
            pc_k32.CloseHandle.side_effect = lambda h: pc_closed.append(h) or 1
            pc = cli_pipe_windows.PipeConnection(303)
            pc_err = []
            def _run_recv():
                try: pc.recv(16)
                except OSError as exc: pc_err.append(exc)
            with mock.patch.object(cli_pipe_windows, "_api", return_value=(pc_k32, None, fake_wintypes)), \
                    mock.patch.object(cli_pipe_windows.ctypes, "byref", side_effect=lambda x: x), \
                    mock.patch.object(cli_pipe_windows.ctypes, "get_last_error", create=True,
                                      side_effect=[cli_pipe_windows.ERROR_IO_PENDING, cli_pipe_windows.ERROR_OPERATION_ABORTED]):
                t_recv = _th.Thread(target=_run_recv)
                t_recv.start()
                self.assertTrue(pc_wait_entered.wait(2.0))
                pc.close()
                self.assertEqual(pc_canceled, [303])
                self.assertEqual(pc_closed, [], "handles must stay open while WaitForSingleObject is active")
                pc_wait_release.set()
                t_recv.join(2.0)
                self.assertEqual(pc_overlapped_handles, [303], "GetOverlappedResult must receive valid local handle")
                self.assertEqual(pc_closed.count(303), 1)
                self.assertEqual(pc_closed.count(404), 1)

            # BackgroundDaemon.stop() calls shutdown() rather than racing close() on an active connection.
            stub_conn = mock.Mock()
            with daemon._lock:
                daemon._connections.add(stub_conn)
            try:
                daemon.stop()
                stub_conn.shutdown.assert_called_once()
                stub_conn.close.assert_not_called()
            finally:
                with daemon._lock:
                    daemon._connections.discard(stub_conn)

            # BackgroundDaemon.stop() keeps endpoint on disk until pool.close() completes.
            ep_stop_state = self.root / "ep-stop-state"
            ep_stop_file = bg_daemon.endpoint_path_for(ep_stop_state)
            ep_stop_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(ep_stop_file.parent, 0o700)
            ep_stop_file.write_text(json.dumps({
                "cli_protocol": bg_daemon.protocol.CLI_PROTOCOL, **addr,
                "pid": os.getpid(), "instance": "stoptest1", "token": "d" * 64,
            }))
            os.chmod(ep_stop_file, 0o600)
            if bg_daemon.protocol.windows_private.WINDOWS:
                bg_daemon.protocol.windows_private.make_private(ep_stop_file, directory=False)
            bg_daemon.owned_paths.own(ep_stop_file)
            daemon.endpoint_path, daemon.instance = ep_stop_file, "stoptest1"
            ep_during_close = []
            real_close = daemon.pool.close
            def _check_ep_then_close():
                ep_during_close.append(ep_stop_file.exists())
                return real_close()
            daemon.pool.close = _check_ep_then_close
            stop_env, should_stop = daemon._dispatch({"op": "stop"})
            self.assertTrue(stop_env["ok"] and should_stop)
            daemon.stop()
            daemon.pool.close = real_close
            self.assertEqual(ep_during_close, [True], "endpoint must remain visible until pool.close() finishes")
            self.assertFalse(ep_stop_file.exists())
        finally:
            daemon.pool.close()


if __name__ == "__main__":
    unittest.main()
