# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit & cross-platform parity tests for v4.0.0 Unified Headless MCP, 3-Tier Discovery,
Batch Programs, Persistent Session $Aliases, post.render/post.measure, and Server Unification."""

import suite_isolation  # noqa: F401  First: isolate from host provider logins.

import base64
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zlib

REPO_ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = REPO_ROOT / "scripts" / "addons_core"
SCRIPTS_ANGELO = REPO_ROOT / "scripts" / "angelo"
for p in (str(ADDONS_CORE), str(SCRIPTS_ANGELO)):
    if p not in sys.path:
        sys.path.insert(0, p)

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_schemas,
    action_shade,
    external_background,
    external_direct_format,
    external_mcp,
    external_mcp_tools,
    headless_gpu_probe,
    headless_mcp_contract,
    headless_session_batch,
    headless_window,
    post_review,
    program_preimages,
    v330_tools_registry,
    worker_direct_client,
    worker_refusals,
)
from angelo_agent.external_clients import AppRegistry  # noqa: E402
import angelo_server_mcp  # noqa: E402
import build_server  # noqa: E402

SAMPLE_BLEND = b"BLENDER-v503" + b"\x00" * 64


def _make_png(width=64, height=64):
    raw = b"".join(b"\x00" + (b"\x40\x80\xc0\xff" * width) for _ in range(height))

    def _chunk(ctype, data):
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")


class _MockWorker:
    """In-memory WorkerProcess double supporting switch_part, execute, precondition, save, and render_still."""

    def __init__(self, part_path, environ=None, *, support_switch=True, fail_on_kind=None):
        self.part = Path(part_path)
        self.environ = environ
        self.support_switch = support_switch
        self.fail_on_kind = fail_on_kind
        self._alive = False
        self.ready = {"ok": True, "layout": {"revision": 0, "objects": []}}
        self.requests = []
        self._next_uid = 100
        self._rev = 0
        self.saved_count = 0

    def start(self):
        self.part.parent.mkdir(parents=True, exist_ok=True)
        if not self.part.exists():
            self.part.write_bytes(SAMPLE_BLEND)
        self._alive = True

    def alive(self):
        return self._alive

    def stop(self):
        self._alive = False

    def request(self, op, timeout=60.0, **fields):
        self.requests.append((op, dict(fields)))
        if op == "switch_part":
            if not self.support_switch:
                return {"error": {"message": "unsupported"}}
            self.part = Path(fields["part"])
            return {"ok": True, "layout": {"revision": self._rev, "objects": []}}
        if op == "vet_source":
            return {"vetted_in_worker": True, "linked_libraries": [], "external_paths": [], "relative_paths": []}
        if op == "save":
            self.saved_count += 1
            self._rev += 1
            self.part.write_bytes(SAMPLE_BLEND)
            st = os.stat(self.part)
            return {"value": str(self.part), "saved_identity": [st.st_dev, st.st_ino],
                    "layout": {"revision": self._rev}, "revision": self._rev}
        if op == "precondition":
            return {"value": {"bound": True}}
        if op == "render_still":
            out = self.part.parent / fields["relative_output"]
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(_make_png(64, 64))
            return {"render": {
                "ok": True, "status": "done", "kind": "RENDER_STILL", "output_path": str(out),
                "format": fields.get("format", "PNG"), "width": 64, "height": 64,
                "bytes": out.stat().st_size, "engine": "CYCLES", "frame": 1, "seconds": 0.1,
                "scene_changed": False,
            }}
        if op == "execute":
            name = fields.get("name")
            args = fields.get("arguments") or {}
            if name == "angelo_scene_program":
                ops = args.get("operations") or []
                created = []
                for item in ops:
                    if self.fail_on_kind and item.get("kind") == self.fail_on_kind:
                        return {"result": {"error": f"simulated failure on {self.fail_on_kind}",
                                           "error_code": "VALIDATION", "scene_changed": False}}
                    params = item.get("parameters") or {}
                    alias = params.get("alias")
                    if alias:
                        self._next_uid += 1
                        h = f"scn:{'a' * 32}:{self._next_uid}"
                        rev = f"{self._next_uid:064x}"
                        created.append({"alias": alias, "name": params.get("name") or alias.lstrip("$"),
                                        "handle": h, "object_revision": rev})
                defer = bool(fields.get("defer_save"))
                saved = None
                if not defer:
                    self.saved_count += 1
                    self._rev += 1
                    saved = str(self.part)
                res = {
                    "status": "committed",
                    "live_revisions": {"status": "COMMITTED", "objects": created},
                }
                return {"result": res, "saved": saved, "revision": self._rev if saved else None}
            if name == "angelo_measure":
                return {"result": {"ok": True, "measurements": args.get("measurements") or []}}
            return {"result": {"ok": True, "tool": name, "arguments": args}}
        return {"value": True}


class UnifiedHeadlessMcpContractTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="v400-hmcp-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = self.root / "state"
        self.state.mkdir()
        self.client = AppRegistry(self.state).connect("claude_code")
        self.blend = self.root / "scene.blend"
        self.blend.write_bytes(SAMPLE_BLEND)

    def test_headless_mode_tool_count_budget_and_zero_desktop_dead_weight(self):
        h = external_mcp_tools.app_tools("headless")
        names = [t["name"] for t in h["tools"]]
        self.assertEqual(names, list(headless_mcp_contract.HEADLESS_TOOL_NAMES))
        self.assertEqual(len(names), 12)
        self.assertIn("angelo_call_tool", names)
        for dead in ("angelo_send", "angelo_status", "angelo_show", "angelo_answer_approval",
                     "angelo_execute_python", "angelo_inspect_preview", "angelo_accept_preview",
                     "angelo_discard_preview", "angelo_job_cancel", "angelo_scene", "angelo_viewport"):
            self.assertNotIn(dead, names)
        total_bytes = len(json.dumps(h, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        inst_bytes = len(h["instructions"].encode("utf-8"))
        self.assertLessEqual(total_bytes, headless_mcp_contract.MAX_HEADLESS_CATALOG_BYTES)
        self.assertLessEqual(inst_bytes, headless_mcp_contract.MAX_HEADLESS_INSTRUCTIONS_BYTES)

    def test_headless_mode_negotiation_and_wrong_document_guard(self):
        srv = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="headless")
        init = srv.answer("initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(init["capabilities"]["experimental"]["angelo"]["mode"], "headless")
        self.assertIn("headless", init["capabilities"]["experimental"]["angelo"]["supportedModes"])
        # Window-only tool is refused in --mode headless without touching any GUI socket.
        with mock.patch.object(srv, "request", side_effect=AssertionError("Must not call GUI socket in headless mode")):
            r_win = srv.call(1, {"name": "angelo_scene", "arguments": {}})
            self.assertTrue(r_win["isError"])
            self.assertEqual(r_win["structuredContent"]["code"], "not_available")
            r_part = srv.call(2, {"name": "angelo_part_open", "arguments": {"name": "p1"}})
            self.assertTrue(r_part["isError"])
            self.assertEqual(r_part["structuredContent"]["code"], "not_available")
            with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "0"}):
                r_no_file = srv.call(3, {"name": "angelo_query", "arguments": {"queries": [{"kind": "SUMMARY"}]}})
                self.assertTrue(r_no_file["isError"])
                self.assertEqual(r_no_file["structuredContent"]["code"], "no_file")
            r_part_arg = srv.call(31, {"name": "angelo_query", "arguments": {"queries": [{"kind": "SUMMARY"}], "part": "p1"}})
            self.assertTrue(r_part_arg["isError"])
            self.assertEqual(r_part_arg["structuredContent"]["code"], "not_available")
            r_hidden = srv.call(4, {"name": "angelo_open_file", "arguments": {"file": str(self.blend), "mode": "hidden"}})
            self.assertTrue(r_hidden["isError"])
            self.assertEqual(r_hidden["structuredContent"]["code"], "not_available")
            # Default ANGELO_P1_ZERO_LIFECYCLE=1 auto-opens a blank scene on first scene tool call in --mode headless.
            srv._background_worker_factory = lambda p, environ=None: _MockWorker(p, environ=environ)
            with mock.patch.dict(os.environ, {"ANGELO_MCP_WORKDIR": str(self.root)}):
                r_auto = srv.call(32, {"name": "angelo_query", "arguments": {"queries": [{"kind": "SUMMARY"}]}})
            self.assertFalse(r_auto["isError"], r_auto)
            self.assertTrue(r_auto["structuredContent"]["session_opened"]["auto_opened"])
            self.assertTrue(r_auto["structuredContent"]["session_opened"]["default_blank"])
            srv.end_sessions()

        # L7: ANGELO_MCP_MODE=headless cannot be downgraded by client initialize negotiation.
        with mock.patch.dict(os.environ, {"ANGELO_MCP_MODE": "headless"}):
            srv_env = external_mcp.Server(self.client, self.state, stdout=io.StringIO())
            init_env = srv_env.answer("initialize", {
                "protocolVersion": "2025-06-18",
                "capabilities": {"experimental": {"angelo": {"mode": "full"}}},
            })
            self.assertEqual(init_env["capabilities"]["experimental"]["angelo"]["mode"], "headless")

        # Desktop compact mode: while a background file is open, window & parallel tools refuse with SESSION_MISMATCH!
        srv_desk = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="compact")
        srv_desk._background_worker_factory = lambda p, environ=None: _MockWorker(p, environ=environ)
        opened = srv_desk.call(10, {"name": "angelo_open_file", "arguments": {"file": str(self.blend), "mode": "background"}})
        self.assertFalse(opened["isError"], opened)
        with mock.patch.object(srv_desk, "request", side_effect=AssertionError("Must not leak to GUI window!")):
            for win_tool in ("angelo_scene", "angelo_viewport", "angelo_send", "angelo_look", "angelo_part_list"):
                bad = srv_desk.call(11, {"name": win_tool, "arguments": {"message": "hi"} if win_tool == "angelo_send" else {}})
                self.assertTrue(bad["isError"], win_tool)
                self.assertEqual(bad["structuredContent"]["code"], "SESSION_MISMATCH", win_tool)
            bad_part = srv_desk.call(12, {"name": "angelo_query", "arguments": {"queries": [{"kind": "SUMMARY"}], "part": "p1"}})
            self.assertTrue(bad_part["isError"])
            self.assertEqual(bad_part["structuredContent"]["code"], "SESSION_MISMATCH")
        srv_desk.end_sessions()

    def test_c1_headless_schemas_roundtrip_real_validators_and_all_277_tier2_under_600b(self):
        from angelo_agent import measure_tool_spec, query_tool_spec, view_spec
        h = external_mcp_tools.app_tools("headless")
        by_name = {t["name"]: t["inputSchema"] for t in h["tools"]}
        qs, ms, vs = by_name["angelo_query"], by_name["angelo_measure"], by_name["angelo_view"]
        self.assertEqual(qs["required"], ["queries"])
        self.assertEqual(ms["required"], ["measurements"])
        self.assertIn("pattern", qs["properties"]["queries"]["items"]["properties"])
        self.assertIn("target_b", ms["properties"]["measurements"]["items"]["properties"])
        self.assertEqual(vs["properties"]["resolution"]["enum"], [256, 384, 512, 768, 1024])
        # Round-trip minimal examples generated from advertised schemas into real validators!
        q_ok = query_tool_spec.validate_query("angelo_query", {qs["required"][0]: [{"kind": "SUMMARY"}]})
        self.assertEqual(q_ok["queries"][0]["kind"], "SUMMARY")
        m_ok = measure_tool_spec.validate_measure("angelo_measure", {
            ms["required"][0]: [{"kind": "BOUNDS", "target": "scn:" + "0" * 32 + ":1"}],
        })
        self.assertEqual(m_ok["measurements"][0]["kind"], "BOUNDS")
        v_ok = view_spec.validate_view("angelo_view", {
            "views": ["ISO"], "resolution": vs["properties"]["resolution"]["enum"][0],
        })
        self.assertEqual(v_ok["resolution"], 256)
        # L1: EVERY single catalog action's Tier-2 signature entry is <= 600 bytes!
        for k in sorted(action_schemas.OPERATION_SCHEMAS):
            entry = headless_mcp_contract.compact_kind_signature_entry(k)
            size = len(json.dumps(entry, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            self.assertLessEqual(size, 600, f"Tier-2 entry for {k} exceeded 600 B ({size} B)")

    def test_cross_platform_open_file_defaults_gpu_probe_and_server_builder(self):
        # 1. On Linux (headless_window.supported() == False), omitted mode defaults cleanly to background.
        srv = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="compact")
        srv._background_worker_factory = lambda p, environ=None: _MockWorker(p, environ=environ)
        with mock.patch.object(headless_window, "supported", return_value=False):
            r_linux = srv.call(1, {"name": "angelo_open_file", "arguments": {"file": str(self.blend)}})
        self.assertFalse(r_linux["isError"], r_linux)
        self.assertEqual(r_linux["structuredContent"]["mode"], "background")
        srv.end_sessions()

        # 2. mode='auto' resolves to 'background' identically on macOS, Windows, and Linux.
        srv2 = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="compact")
        srv2._background_worker_factory = lambda p, environ=None: _MockWorker(p, environ=environ)
        r_auto = srv2.call(2, {"name": "angelo_open_file", "arguments": {"file": str(self.blend), "mode": "auto"}})
        self.assertFalse(r_auto["isError"], r_auto)
        self.assertEqual(r_auto["structuredContent"]["mode"], "background")
        srv2.end_sessions()

        # 3. Unified GPU probe respects ANGELO_HEADLESS_CPU_ONLY=1 identically on macOS, Windows, Linux.
        for plat in ("darwin", "win32", "linux"):
            ok, why = headless_gpu_probe.fast_offscreen_available(
                platform=plat, environ={"ANGELO_HEADLESS_CPU_ONLY": "1"},
            )
            self.assertFalse(ok, plat)
            self.assertIn("policy", why)

        # 4. Cross-platform build_server.py resolves valid plans & single-source presets on macOS, Windows, Linux.
        gpu_cmake = (REPO_ROOT / "build_files" / "cmake" / "config" / "angelo_server_gpu.cmake").read_text(encoding="utf-8")
        self.assertIn("if(APPLE)", gpu_cmake)
        self.assertIn("elseif(WIN32)", gpu_cmake)
        self.assertIn("WITH_CYCLES_CUDA_BINARIES", gpu_cmake)
        self.assertIn("ANGELO_GPU_SIM_ENABLE_CUDA", gpu_cmake)
        for plat in ("macos", "windows", "linux"):
            for variant in ("cpu", "gpu"):
                plan = build_server.resolve_build_plan(variant, root_dir=REPO_ROOT, platform=plat, environ={})
                self.assertEqual(plan["platform"], plat)
                self.assertEqual(plan["variant"], variant)
                self.assertTrue(plan["preset"].is_file())
                if plat == "windows":
                    self.assertIn("--config", plan["build_cmd"])

    def test_unified_angelo_server_mcp_exposes_identical_12_tools_saveback_and_confinement(self):
        legacy_list = angelo_server_mcp.dispatch_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                                     "http://127.0.0.1:8420", mode="legacy")
        self.assertIn("angelo_server_health", {t["name"] for t in legacy_list["result"]["tools"]})

        unified_list = angelo_server_mcp.dispatch_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                                                      "http://127.0.0.1:8420", mode="unified")
        unified_names = [t["name"] for t in unified_list["result"]["tools"]]
        local_names = [t["name"] for t in external_mcp_tools.app_tools("headless")["tools"]]
        self.assertEqual(unified_names, local_names)

        # C2 + H5: mocked unified bridge verifies save-back on close + path traversal & overwrite confinement!
        calls = []

        def fake_srv(tool, args, base_url, **kw):
            calls.append((tool, dict(args)))
            if tool == "angelo_server_session_create":
                return {"ok": True, "session_id": "srv-s1", "preview_url": "http://127.0.0.1:8420/v1/preview/tok/"}
            if tool == "angelo_server_session_tool":
                return {"ok": True, "result": {"objects": []}}
            if tool == "angelo_server_session_export":
                return {"ok": True, "download_url": "/v1/sessions/srv-s1/files/" + args.get("output_path", "out.blend")}
            if tool == "angelo_server_download":
                dest = Path(args["output_path"])
                if not args.get("overwrite", True) and dest.exists():
                    return {"ok": False, "error": "exists", "error_code": "FILE_EXISTS"}
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(SAMPLE_BLEND)
                return {"ok": True, "output_path": str(dest), "bytes": len(SAMPLE_BLEND)}
            if tool == "angelo_server_session_close":
                return {"ok": True}
            return {"ok": True}

        from angelo_server_mcp_unified import UnifiedServerBridge
        bridge = UnifiedServerBridge(fake_srv)
        cloud_blend = self.root / "new_cloud.blend"
        r_open = angelo_server_mcp.dispatch_rpc(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "angelo_open_file", "arguments": {"file": str(cloud_blend)}}},
            "http://127.0.0.1:8420", mode="unified", bridge=bridge,
        )
        self.assertFalse(r_open["result"]["isError"], r_open)
        self.assertIn("action_signatures", r_open["result"]["structuredContent"])
        self.assertTrue(r_open["result"]["structuredContent"].get("created_new"))
        # H5: path traversal on angelo_export_file MUST be refused!
        r_esc = angelo_server_mcp.dispatch_rpc(
            {"jsonrpc": "2.0", "id": 40, "method": "tools/call",
             "params": {"name": "angelo_export_file", "arguments": {"output": "../escape.glb"}}},
            "http://127.0.0.1:8420", mode="unified", bridge=bridge,
        )
        self.assertTrue(r_esc["result"]["isError"])
        # H5: silent overwrite MUST be refused when overwrite=False!
        existing_glb = self.root / "model.glb"
        existing_glb.write_bytes(b"original")
        r_ov = angelo_server_mcp.dispatch_rpc(
            {"jsonrpc": "2.0", "id": 41, "method": "tools/call",
             "params": {"name": "angelo_export_file", "arguments": {"output": "model.glb"}}},
            "http://127.0.0.1:8420", mode="unified", bridge=bridge,
        )
        self.assertTrue(r_ov["result"]["isError"])
        self.assertEqual(existing_glb.read_bytes(), b"original")
        r_cat = angelo_server_mcp.dispatch_rpc(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "angelo_action_catalog_search", "arguments": {"kinds": ["object_shade", "create_primitive"]}}},
            "http://127.0.0.1:8420", mode="unified", bridge=bridge,
        )
        self.assertFalse(r_cat["result"]["isError"])
        self.assertEqual([m["kind"] for m in r_cat["result"]["structuredContent"]["matches"]], ["object_shade", "create_primitive"])
        r_q = angelo_server_mcp.dispatch_rpc(
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "angelo_query", "arguments": {"queries": [{"kind": "SUMMARY"}]}}},
            "http://127.0.0.1:8420", mode="unified", bridge=bridge,
        )
        self.assertFalse(r_q["result"]["isError"])
        # C2: close MUST export + download save-back to cloud_blend BEFORE closing remote session!
        r_close = angelo_server_mcp.dispatch_rpc(
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
             "params": {"name": "angelo_close_file", "arguments": {}}},
            "http://127.0.0.1:8420", mode="unified", bridge=bridge,
        )
        self.assertFalse(r_close["result"]["isError"], r_close)
        self.assertTrue(cloud_blend.is_file())
        self.assertEqual(r_close["result"]["structuredContent"]["saved_to"], str(cloud_blend))
        self.assertEqual([c[0] for c in calls], [
            "angelo_server_session_create", "angelo_server_session_tool",
            "angelo_server_session_export", "angelo_server_download", "angelo_server_session_close",
        ])


class DiscoveryBatchingAliasesAndPostTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="v400-batch-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = self.root / "state"
        self.state.mkdir()
        self.client = AppRegistry(self.state).connect("claude_code")

    def test_3tier_discovery_and_object_shade_registration(self):
        # Tier-1 core card includes object_shade & key actions.
        card = headless_mcp_contract.build_core_signature_card()
        self.assertIn("object_shade[obj]", card)
        self.assertIn("create_primitive[create]", card)
        self.assertLessEqual(len(card.encode("utf-8")), 4096)

        # Tier-2 batch kinds lookup via angelo_action_catalog_search (<= 600 B per kind).
        validated = v330_tools_registry.validate_v330_tool(
            "angelo_action_catalog_search",
            {"kinds": ["object_shade", "create_primitive", "material_pbr_setup", "nonexistent_kind_xyz"]},
        )
        res = v330_tools_registry.execute_catalog_search(validated)
        self.assertEqual([m["kind"] for m in res["matches"]], ["object_shade", "create_primitive", "material_pbr_setup"])
        for m in res["matches"]:
            self.assertLessEqual(len(json.dumps(m, separators=(",", ":")).encode("utf-8")), 600)
        self.assertEqual(res["missing"][0]["kind"], "nonexistent_kind_xyz")

        # Tier-3 error schema remains <= 6144 B and carries derived signatures.
        err_schema = external_direct_format.exact_schema_for(
            "angelo_scene_program",
            arguments={"mode": "APPLY", "operations": [{"kind": "object_shade", "target": "o1", "parameters": {}}]},
            error_message="object_shade invalid mode",
        )
        self.assertLessEqual(len(json.dumps(err_schema, separators=(",", ":")).encode("utf-8")), 6144)

        # object_shade validates cleanly in action_catalog.
        op = action_catalog.validate_operation({
            "kind": "object_shade", "target": "scn:" + "0" * 32 + ":1",
            "parameters": {"mode": "AUTO_SMOOTH", "angle_deg": 35.0},
        })
        self.assertEqual(op["parameters"]["mode"], "AUTO_SMOOTH")
        self.assertEqual(op["parameters"]["angle_deg"], 35.0)

    def test_lazy_create_if_missing_single_boot_session_aliases_multi_program_and_post_render(self):
        spawned = []

        def factory(p, environ=None):
            w = _MockWorker(p, environ=environ, support_switch=True)
            spawned.append(w)
            return w

        srv = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="headless")
        srv._background_worker_factory = factory
        new_blend = self.root / "brand_new_scene.blend"
        self.assertFalse(new_blend.exists())

        # 1. Lazy create-if-missing without output= or in_place= + single worker reuse via switch_part!
        r_open = srv.call(1, {"name": "angelo_open_file", "arguments": {"file": str(new_blend)}})
        self.assertFalse(r_open["isError"], r_open)
        self.assertTrue(new_blend.is_file())
        self.assertIn("action_signatures", r_open["structuredContent"])
        # Only 1 worker actually started (init_client's worker switched onto target; target's unstarted mock never started).
        started_workers = [w for w in spawned if w.requests or w.alive()]
        self.assertEqual(len(started_workers), 1)
        w = started_workers[0]
        self.assertTrue(any(op == "switch_part" for op, _ in w.requests))

        # 2. Multi-program batch: 2 programs in ONE MCP call, single save on final program, session $alias persists!
        w.saved_count = 0
        r_batch = srv.call(2, {
            "name": "angelo_scene_program",
            "arguments": {
                "mode": "APPLY",
                "programs": [
                    {"operations": [{"kind": "create_primitive", "target": None,
                                     "parameters": {"primitive": "UV_SPHERE", "name": "Orb", "alias": "$orb"}}]},
                    {"operations": [{"kind": "object_shade", "target": "$orb",
                                     "parameters": {"mode": "SMOOTH"}}]},
                ],
                "post": {
                    "render": {"output": "renders/orb.png", "resolution": [64, 64], "samples": 4, "attach_thumbnail": True},
                },
            },
        })
        self.assertFalse(r_batch["isError"], r_batch)
        sc = r_batch["structuredContent"]
        self.assertTrue(sc["batch"])
        self.assertEqual(sc["completed"], 2)
        # Step 0 had defer_save=True, Step 1 had defer_save=False -> exactly 1 save!
        self.assertEqual(w.saved_count, 1)
        # Verify Step 1 expanded $orb to the real long handle from Step 0!
        exec_calls = [f for op, f in w.requests if op == "execute" and f.get("name") == "angelo_scene_program"]
        self.assertEqual(len(exec_calls), 2)
        step1_target = exec_calls[1]["arguments"]["operations"][0]["target"]
        self.assertTrue(step1_target.startswith("scn:"), f"Expected expanded handle, got {step1_target!r}")
        # Verify post.render registered j1 / last_job AND returned inline MCP image block!
        self.assertEqual(sc["job_id"], "j1")
        self.assertEqual(sc["last_job"], "j1")
        self.assertIn("render", sc["post"]["completed"])
        self.assertTrue((self.root / "renders" / "orb.png").is_file())
        img_blocks = [b for b in r_batch["content"] if b.get("type") == "image"]
        self.assertEqual(len(img_blocks), 1)
        self.assertEqual(img_blocks[0]["mimeType"], "image/png")

        # 3. Subsequent angelo_measure can reference $orb directly across calls!
        r_meas = srv.call(3, {
            "name": "angelo_measure",
            "arguments": {"measurements": [{"kind": "BOUNDS", "target": "$orb"}]},
        })
        self.assertFalse(r_meas["isError"], r_meas)
        meas_calls = [f for op, f in w.requests if op == "execute" and f.get("name") == "angelo_measure"]
        self.assertEqual(len(meas_calls), 1)
        self.assertTrue(meas_calls[0]["arguments"]["measurements"][0]["target"].startswith("scn:"))

        # 4. Recreating $orb in a later program: strict ALIAS_COLLISION when ANGELO_P1_ZERO_LIFECYCLE=0, scoped rebind when 1!
        with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "0"}):
            r_col = srv.call(4, {
                "name": "angelo_scene_program",
                "arguments": {
                    "mode": "APPLY",
                    "operations": [{"kind": "create_primitive", "target": None,
                                    "parameters": {"primitive": "CUBE", "name": "Dup", "alias": "$orb"}}],
                },
            })
            self.assertTrue(r_col["isError"])
            self.assertEqual(r_col["structuredContent"]["error_code"], "ALIAS_COLLISION")
        with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "1"}):
            r_dup = srv.call(5, {
                "name": "angelo_scene_program",
                "arguments": {
                    "mode": "APPLY",
                    "operations": [
                        {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "name": "A", "alias": "$intra"}},
                        {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "name": "B", "alias": "$intra"}},
                    ],
                },
            })
            self.assertTrue(r_dup["isError"])
            self.assertEqual(r_dup["structuredContent"]["error_code"], "ALIAS_COLLISION")
        srv.end_sessions()

    def test_audit_hardening_preimages_pool_preempt_h2_h6_pbr_and_shade(self):
        # H4: program_preimages strictly refuses property_set + operator_run even on different targets (soundness!).
        scene_h = "scn:" + "1" * 32 + ":0"
        obj_h = "scn:" + "1" * 32 + ":5"
        dummy_scene = SimpleNamespace(
            camera=None, sequence_editor=None, compositor_effects=None,
            render=SimpleNamespace(bake=SimpleNamespace(cage_object=None)),
        )
        backend = SimpleNamespace(scene=dummy_scene)
        mixed_binding = {
            "scene": {"handle": scene_h},
            "originals": {obj_h: SimpleNamespace(data=None, session_uid=5)},
            "program": {"operations": [
                {"kind": "property_set", "target": scene_h, "parameters": {"values": {"render.resolution_x": 1280}}},
                {"kind": "operator_run", "target": obj_h, "parameters": {"operator": "object.shade_smooth", "properties": {}}},
            ]},
        }
        with self.assertRaises(Exception) as ctx:
            program_preimages.capture_binding(backend, mixed_binding)
        self.assertIn("own program", str(ctx.exception))

        # H2: unlisted alias creator (e.g. object_convert) triggers ALIAS_COLLISION in legacy mode & intra-program duplicates!
        with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "0"}):
            with self.assertRaises(headless_session_batch.AliasCollisionError):
                headless_session_batch.prepare_session_aliases(
                    "angelo_scene_program",
                    {"mode": "APPLY", "operations": [
                        {"kind": "object_convert", "target": obj_h, "parameters": {"to": "MESH", "alias": "$tree"}},
                    ]},
                    {"$tree": obj_h}, None,
                )

        # M4: prune_aliases_from_layout frees deleted object's alias.
        aliases = {"$tree": obj_h}
        headless_session_batch.prune_aliases_from_layout(aliases, {"objects": []})
        self.assertEqual(aliases, {})

        # H3: preemptive stop(save_dirty=False) kills pooled worker immediately without reset_idle or reuse!
        from angelo_agent.external_background_pool import WarmWorkerPool, _PooledWorkerHandle
        raw_workers = []

        def _pool_factory(path, environ=None):
            w = _MockWorker(path, environ=environ)
            raw_workers.append(w)
            return w

        pool = WarmWorkerPool(target_warm=1, max_workers=2, worker_factory=_pool_factory, eager_warm=False)
        try:
            handle = _PooledWorkerHandle(pool, self.root / "p.blend")
            handle.start()
            handle.stop(preempt=True)
            self.assertEqual(pool.stats()["warm_ready"], 0)
            self.assertFalse(any(op == "reset_idle" for op, _ in raw_workers[0].requests))
            self.assertFalse(raw_workers[0].alive())
        finally:
            pool.close()

        # H6: GPU-less post.preview strips preview instead of refusing edit, and RENDERED skips GPU check!
        from angelo_agent import headless_worker_helpers as hwh
        fake_host = SimpleNamespace(gpu=mock.Mock(side_effect=RuntimeError("no GPU")))
        args_rendered = {"name": "angelo_scene_program", "arguments": {
            "mode": "APPLY", "operations": [], "post": {"preview": {"shading": "RENDERED", "attach": "small"}},
        }}
        out_r, err_r = hwh.prepare_post_preview_for_edit(fake_host, args_rendered)
        self.assertIsNone(err_r)
        fake_host.gpu.assert_not_called()
        args_solid = {"name": "angelo_scene_program", "arguments": {
            "mode": "APPLY", "operations": [], "post": {"preview": {"shading": "SOLID", "attach": "small"}},
        }}
        out_s, err_s = hwh.prepare_post_preview_for_edit(fake_host, args_solid)
        self.assertIn("no GPU", err_s)
        self.assertNotIn("post", out_s)
        finished = hwh.finish_post_preview_for_edit({"status": "committed"}, None, err_s)
        self.assertFalse(finished["post"]["ok"])
        self.assertEqual(finished["post"]["failed_step"], "preview")

        # M5: material_pbr_setup collision guard (local-only, ERROR refuses, REUSE refuses PBR overrides & assigns cleanly).
        existing_mat = SimpleNamespace(name="Gold", library=None, node_tree=SimpleNamespace(nodes=[]))
        linked_mat = SimpleNamespace(name="LinkedGold", library=SimpleNamespace(name="lib.blend"), node_tree=None)
        fake_bpy = SimpleNamespace(data=SimpleNamespace(materials={"Gold": existing_mat, "LinkedGold": linked_mat}))
        fake_obj = SimpleNamespace(name="Orb", data=SimpleNamespace(materials=[]))
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            helpers_mod = importlib.import_module("angelo_agent.v330_domain_nodes_scene_helpers")
            with self.assertRaises(Exception) as err_ctx:
                helpers_mod.resolve_existing_pbr_material(
                    fake_bpy, fake_obj, {"material_name": "Gold", "on_exists": "ERROR"},
                )
            self.assertIn("already exists", str(err_ctx.exception))
            # Linked material does NOT falsely collide with a new local material of the same name.
            self.assertIsNone(helpers_mod.resolve_existing_pbr_material(
                fake_bpy, fake_obj, {"material_name": "LinkedGold", "on_exists": "ERROR"},
            ))
            # REUSE refuses silent PBR overrides!
            with self.assertRaises(Exception) as ov_ctx:
                helpers_mod.resolve_existing_pbr_material(
                    fake_bpy, fake_obj, {"material_name": "Gold", "on_exists": "REUSE", "base_color": [1, 0, 0, 1]},
                )
            self.assertIn("overrides", str(ov_ctx.exception))
            # REUSE without overrides succeeds and assigns existing material.
            reused = helpers_mod.resolve_existing_pbr_material(
                fake_bpy, fake_obj, {"material_name": "Gold", "on_exists": "REUSE"},
            )
            self.assertIs(reused, existing_mat)
            self.assertEqual(fake_obj.data.materials, [existing_mat])
            renamed = helpers_mod.resolve_existing_pbr_material(
                fake_bpy, fake_obj, {"material_name": "Gold", "on_exists": "RENAME"},
            )
            self.assertIsNone(renamed)

        # M7: object_shade is in V400_GEOMETRY_KEEPS and exposes keep_sharp_edges=True default.
        from angelo_agent import action_v400_registry
        self.assertIn("object_shade", action_v400_registry.V400_GEOMETRY_KEEPS)
        self.assertIn("keep_sharp_edges", action_shade.OBJECT_SHADE_SCHEMA["properties"])

        # post.measure validates cleanly with canonical 'measurements' and unblocked read tools are in worker_tools.
        vp = post_review.validate_post({"measure": [{"kind": "BOUNDS", "target": "$orb"}]})
        self.assertIn("measure", vp)
        reads, _edits = worker_refusals.worker_tools()
        for t in ("angelo_blend_file", "angelo_web_check", "angelo_skeleton_check", "angelo_game_ready_check"):
            self.assertIn(t, reads)
        self.assertIsNotNone(worker_refusals.in_worker("angelo_blend_file", {"file": "/tmp/other.blend"}))
        self.assertIsNone(worker_refusals.in_worker("angelo_blend_file", {}))

    def test_no_numpy_ok_and_strict_500_line_caps(self):
        caps = {
            "headless_gpu_probe.py": 500,
            "headless_mcp_contract.py": 500,
            "mcp_tool_routing.py": 500,
            "headless_session_batch.py": 500,
            "headless_worker_helpers.py": 500,
            "action_shade.py": 500,
            "external_mcp.py": 500,
            "external_mcp_tools.py": 480,
            "external_mcp_hidden.py": 500,
            "external_background.py": 500,
            "external_background_pool.py": 500,
            "worker_direct_client.py": 500,
            "worker_host.py": 500,
            "worker_render.py": 500,
            "post_review.py": 500,
            "v330_domain_nodes_scene_ops.py": 450,
        }
        for fn, cap in caps.items():
            path = ADDONS_CORE / "angelo_agent" / fn
            lines = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(lines, cap, f"{fn} has {lines} lines (cap {cap})")
        probe = (
            "import sys; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(ADDONS_CORE)!r}); "
            "import angelo_agent.headless_gpu_probe, angelo_agent.headless_mcp_contract, "
            "angelo_agent.mcp_tool_routing, angelo_agent.headless_session_batch, angelo_agent.headless_worker_helpers, "
            "angelo_agent.action_shade; print('OK')"
        )
        out = subprocess.check_output([sys.executable, "-c", probe], text=True)
        self.assertEqual(out.strip(), "OK")


    def test_headless_ergonomics_confined_abs_paths_mesh_limits_and_named_unknowns(self):
        from types import SimpleNamespace
        from angelo_agent import (
            action_schema_types, headless_session_batch, identifiers, program_admission, worker_export, worker_render,
        )
        # 1. Confined absolute output inside workspace normalizes cleanly; outside-workspace remains strictly rejected.
        inside_glb = self.root / "sub" / "hero.glb"
        out_p, _tgt, _fmt = worker_export.prepare_background_output(self.root, export_format="GLB", output=str(inside_glb))
        self.assertEqual(out_p, inside_glb)
        with self.assertRaises(ValueError):
            worker_export.prepare_background_output(self.root, export_format="GLB", output="/etc/escape.glb")
        inside_png = self.root / "hero.png"
        rel_png, fmt_png = worker_render.prepare_background_render_output(self.root, str(inside_png), "PNG")
        self.assertEqual((rel_png, fmt_png), ("hero.png", "PNG"))
        with self.assertRaises(ValueError):
            worker_render.prepare_background_render_output(self.root, "/etc/escape.png", "PNG")

        # 2. Undocumented fields name the offending key and allowed fields.
        with self.assertRaises(ValueError) as ctx:
            action_schema_types._validate({"bogus": 1}, {"type": "object", "properties": {"size": {"type": "number"}}}, "p")
        self.assertIn("unknown: bogus", str(ctx.exception))
        self.assertIn("allowed: size", str(ctx.exception))

        # 3. Object-only admission permits >100K-vert meshes while geometry admission still enforces limits.
        big = SimpleNamespace(
            mode="OBJECT", library=None, is_editable=True, instance_collection=None, type="MESH",
            name="OakTree", session_uid=99, keys=lambda: (), modifiers=(), constraints=(), animation_data=None,
            data=SimpleNamespace(session_uid=100, keys=lambda: (), materials=(), shape_keys=None, animation_data=None,
                                 vertices=[None] * 180000, edges=[None] * 300000, polygons=[None] * 150000),
        )
        with mock.patch.object(program_admission, "assert_supported_custom_links", return_value=None):
            self.assertEqual(program_admission.admit_input(big, (100000, 200000, 200000), check_mesh_limits=False), 0)
            with self.assertRaises(Exception):
                program_admission.admit_input(big, (100000, 200000, 200000), check_mesh_limits=True)

        # 4. Headless defaults auto-fill mode='APPLY', bind scene target for scene-only ops, and expand nested refs.
        tbl = identifiers.IdentifierTable()
        scn_h = "scn:" + "a" * 32 + ":1"
        obj_h = "scn:" + "a" * 32 + ":58"
        tbl.scene_handle = scn_h
        tbl.short_handle(scn_h)
        s_obj = tbl.short_handle(obj_h)
        filled = headless_session_batch._autofill_headless_program_defaults(
            {"operations": [{"kind": "world_configure", "target": None, "parameters": {"strength": 1.0}}]}, tbl,
        )
        self.assertEqual(filled["mode"], "APPLY")
        self.assertEqual(filled["operations"][0]["target"], scn_h)
        aliased = headless_session_batch.prepare_session_aliases(
            "angelo_scene_program",
            {"mode": "APPLY", "operations": [{"kind": "treegen_studio", "target": scn_h,
                                               "parameters": {"operation": "EDIT_PLANT", "target_object": s_obj, "head_object": "$hero"}}]},
            {"$hero": obj_h}, tbl,
        )
        self.assertEqual(aliased["operations"][0]["parameters"]["target_object"], obj_h)
        self.assertEqual(aliased["operations"][0]["parameters"]["head_object"], obj_h)

        # 5. Round 6 systemic fixes: weathering target_objects $alias expansion, object_duplicate mesh-limit exemption,
        #    and render_still scene_revision refresh.
        w_aliased = headless_session_batch.prepare_session_aliases(
            "angelo_scene_program",
            {"mode": "APPLY", "operations": [{"kind": "weathering_ops", "target": scn_h,
                                              "parameters": {"operation": "APPLY_SHADER", "target_objects": ["$hero"],
                                                             "ground_object": "$hero"}}]},
            {"$hero": obj_h}, tbl,
        )
        self.assertEqual(w_aliased["operations"][0]["parameters"]["target_objects"], [obj_h])
        self.assertEqual(w_aliased["operations"][0]["parameters"]["ground_object"], obj_h)

        import threading, types
        from angelo_agent import stage_paths, worker_direct_client
        ab_src = (Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/action_budget.py").read_text()
        self.assertIn("'object_duplicate'", ab_src)
        self.assertIn("p.get('source') in refs", ab_src)

        class _StoredProp:
            keywords = {"default": 0.0, "update": lambda s, c: None}
        class _CallbackProp:
            keywords = {"get": lambda s: 1.0}
        class _FakePG:
            __annotations__ = {"strength": _StoredProp(), "computed": _CallbackProp()}
        fake_rna = types.SimpleNamespace(identifier="_FakePG_NotInBpyTypes", base=None)
        with mock.patch.object(stage_paths, "_bpy", return_value=types.SimpleNamespace(types=types.SimpleNamespace())):
            self.assertFalse(stage_paths.python_callbacks(fake_rna, "strength", cls=_FakePG))
            self.assertTrue(stage_paths.python_callbacks(fake_rna, "computed", cls=_FakePG))

        class _FakeWorker:
            def alive(self): return True
            def request(self, op, timeout, **kw):
                return {"render": {"ok": True, "output_path": "x.png"}, "scene_revision": "b" * 64}
        c = object.__new__(worker_direct_client.WorkerDirectClient)
        c.lock = threading.Lock()
        c._state_lock = threading.Lock()
        c.closed = False
        c.gpu_verdict = None
        c.worker = _FakeWorker()
        c.table = tbl
        tbl._observed[scn_h] = "a" * 64
        c.render_still("x.png")
        self.assertEqual(tbl._observed.get(scn_h), "b" * 64)

    def test_headless_round2_systemic_fixes(self):
        from angelo_agent import (
            action_catalog, action_schemas, headless_session_batch, identifiers, post_review,
            query_tool_spec, v330_tools_registry,
        )

        # 1. repeat with '=expr' scale string validates without TypeError on abs().
        rep = action_catalog.validate_operation({
            "kind": "repeat", "target": None,
            "parameters": {
                "alias_prefix": "V", "pattern": "LINEAR", "count": 4,
                "primitive": {"primitive": "CUBE", "size": 1, "name": "Voussoir"},
                "scale": [0.42, "=0.98+0.05*sin(i*7.3)", 0.35], "instance_of": False,
            },
        })
        self.assertEqual(rep["kind"], "repeat")

        # 2. material_principled supports Blender 5.3 physical PBR sockets (glass/SSS/coat).
        mat = action_catalog.validate_operation({
            "kind": "material_principled", "target": "$glass",
            "parameters": {"name": "ClearGlass", "inputs": {
                "Base Color": [1, 1, 1, 1], "Roughness": 0.02, "IOR": 1.5,
                "Transmission Weight": 1.0, "Subsurface Weight": 0.0, "Subsurface Scale": 0.005,
                "Subsurface Radius": [1.0, 0.2, 0.1], "Coat Weight": 0.2, "Specular IOR Level": 0.5,
            }},
        })
        self.assertEqual(mat["parameters"]["inputs"]["Transmission Weight"], 1.0)

        # 3. object_join permits up to 256 sources (e.g. joining repeat(count=64) pavers in 1 call).
        join_op = action_catalog.validate_operation({
            "kind": "object_join", "target": "$P_00",
            "parameters": {"sources": [f"$P_{i:02d}" for i in range(1, 64)]},
        })
        self.assertEqual(len(join_op["parameters"]["sources"]), 63)

        # 4. catalog_search(kinds=[...], include_schema=True|compact=False) returns full fields incl. nested settings.
        full_res = v330_tools_registry.execute_catalog_search({
            "kinds": ["light_create", "treegen_studio"], "compact": False, "include_schema": True,
        })
        self.assertFalse(full_res["compact"])
        by_k = {m["kind"]: m for m in full_res["matches"]}
        self.assertIn("light_type", by_k["light_create"]["parameters"]["settings"]["fields"])
        self.assertIn("object_name", by_k["treegen_studio"]["parameters"])
        self.assertIn("parameters_schema", by_k["light_create"])

        # 5. post.save accepts True; query_tool_spec case-folds fields & names unknown + allowed fields.
        self.assertEqual(post_review.validate_post({"save": True})["save"], True)
        q_ok = query_tool_spec.validate_query("angelo_query", {
            "queries": [{"kind": "OBJECT", "target": "scn:" + "a" * 32 + ":2", "fields": ["materials", "transform"]}],
        })
        self.assertEqual(q_ok["queries"][0]["fields"], ["MATERIALS", "TRANSFORM"])
        with self.assertRaises(ValueError) as qctx:
            query_tool_spec.validate_query("angelo_query", {
                "queries": [{"kind": "OBJECT", "target": "scn:" + "a" * 32 + ":2", "fields": ["vertex_groups"]}],
            })
        self.assertIn("unknown: VERTEX_GROUPS", str(qctx.exception))
        self.assertIn("allowed:", str(qctx.exception))

        # 6. _auto_hydrate_listing_revisions parses observed_objects and _ensure_scene_handle fetches SETTINGS.
        tbl = identifiers.IdentifierTable()
        scn_h = "scn:" + "b" * 32 + ":1"
        obj_h = "scn:" + "b" * 32 + ":9"
        s_rev, o_rev = "1" * 64, "2" * 64
        tbl.short_handle(obj_h)
        tbl._missing[obj_h] = {"reason": "SEARCH_BUDGET"}

        class _FakeWorker:
            def request(self, op, timeout, **kw):
                q0 = kw["arguments"]["queries"][0]["kind"]
                if q0 == "SETTINGS":
                    return {"result": {"observed_scene_settings": {"handle": scn_h, "revision": s_rev},
                                       "observed_objects": [{"handle": scn_h, "object_revision": s_rev}]}}
                return {"result": {"observed_objects": [{"handle": obj_h, "object_revision": o_rev}]}}

        fake_client = SimpleNamespace(table=tbl, worker=_FakeWorker(), session_id="s1")
        self.assertEqual(headless_session_batch._ensure_scene_handle(fake_client), scn_h)
        self.assertEqual(tbl.observed(scn_h), s_rev)
        ok = headless_session_batch._auto_hydrate_listing_revisions(
            fake_client, {"operations": [{"kind": "transform", "target": tbl.short_handle(obj_h), "parameters": {}}]},
        )
        self.assertTrue(ok)
        self.assertEqual(tbl.observed(obj_h), o_rev)

    def test_round3_epoch_scene_refresh_parent_hydration_render_overwrite_and_mesh_exempt(self):
        from angelo_agent import external_direct_format, headless_worker_helpers, identifiers, worker_render

        # 1. Epoch-stale scene_handle automatically refreshes SETTINGS, and observe_direct updates scene_handle.
        tbl = identifiers.IdentifierTable()
        old_scn, new_scn = "scn:" + "a" * 32 + ":1", "scn:" + "b" * 32 + ":1"
        new_obj = "scn:" + "b" * 32 + ":42"
        rev_old, rev_new, rev_obj = "1" * 64, "2" * 64, "3" * 64
        tbl.short_handle(old_scn)
        tbl.scene_handle = old_scn
        tbl.observe({"objects": [{"handle": old_scn, "object_revision": rev_old}]})
        # Newer-epoch object enters table (e.g. after reload / open_file).
        tbl.short_handle(new_obj)
        tbl._missing[new_obj] = {"reason": "BUDGET", "detail": "cooperative_post_commit_budget"}

        class _EpochWorker:
            def request(self, op, timeout, **kw):
                q0 = kw["arguments"]["queries"][0]
                if q0["kind"] == "SETTINGS":
                    return {"result": {"observed_scene_settings": {"handle": new_scn, "revision": rev_new},
                                       "observed_objects": [{"handle": new_scn, "object_revision": rev_new}]}}
                return {"result": {"observed_objects": [{"handle": new_obj, "object_revision": rev_obj}]}}

        cli = SimpleNamespace(table=tbl, worker=_EpochWorker(), session_id="s-ep")
        self.assertEqual(headless_session_batch._ensure_scene_handle(cli), new_scn)
        self.assertEqual(tbl.observed(new_scn), rev_new)

        # 2. retry_precondition_if_hydrated hydrates parent/cooperative_post_commit_budget handles cleanly.
        pre_err = {
            "error": "Declare every existing parent ... ('Assembly': o2 has no revision in your latest observation)",
            "error_code": "VALIDATION",
            "refusal_details": {"handles": [new_obj]},
        }
        self.assertTrue(headless_worker_helpers.retry_precondition_if_hydrated(cli, "angelo_scene_program", pre_err))
        self.assertEqual(tbl.observed(new_obj), rev_obj)

        # observe_direct updates table.scene_handle from angelo_query and committed live_revisions.
        scn_c, rev_c = "scn:" + "c" * 32 + ":1", "4" * 64
        external_direct_format.observe_direct(tbl, "angelo_query", {
            "observed_scene_settings": {"handle": scn_c, "revision": rev_c},
            "observed_objects": [],
        })
        self.assertEqual(tbl.scene_handle, scn_c)
        self.assertEqual(tbl.observed(scn_c), rev_c)

        # 3. Same-session RENDER_STILL auto-overwrites its own output; pre-existing files remain protected unless overwrite=True.
        seen_ow = []
        class _OwClient:
            def render_still(self, rel_out, **kw):
                seen_ow.append((rel_out, kw.get("overwrite")))
                p = self.root / rel_out
                p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24)
                return {"ok": True, "status": "done", "kind": "RENDER_STILL", "output_path": str(p),
                        "format": "PNG", "width": 64, "height": 64, "bytes": 32, "engine": "CYCLES", "seconds": 0.1}
        ow_cli = _OwClient()
        ow_cli.root = self.root
        import threading
        sess = SimpleNamespace(
            target=self.root / "s.blend", state_directory=None, environ={}, client=ow_cli,
            _lock=threading.Lock(), _touch_used=lambda: None,
        )
        (self.root / "preexisting.png").write_bytes(b"old")
        worker_render.background_session_job_start(sess, {"kind": "RENDER_STILL", "output": "preexisting.png"})
        worker_render.background_session_job_start(sess, {"kind": "RENDER_STILL", "output": "preexisting.png"})
        worker_render.background_session_job_start(sess, {"kind": "RENDER_STILL", "output": "other.png", "overwrite": True})
        self.assertEqual(seen_ow, [("preexisting.png", False), ("preexisting.png", True), ("other.png", True)])

        # 4. _mesh_limit_exempt admits modifier-free >100K meshes only for object-level ops.
        import types as _t
        fake_bpy = _t.ModuleType("bpy")
        fake_bpy.types = _t.ModuleType("bpy.types")
        fake_mu = _t.ModuleType("mathutils")
        fake_mu.Vector = tuple
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "mathutils": fake_mu}):
            import angelo_agent.action_budget as action_budget
            tree = SimpleNamespace(type="MESH", modifiers=[])
            mod_tree = SimpleNamespace(type="MESH", modifiers=[SimpleNamespace(type="SUBSURF")])
            ctx_t = SimpleNamespace(objects={"h1": tree}, aliases={},
                                    operations=({"kind": "transform", "target": "h1", "parameters": {}},))
            ctx_b = SimpleNamespace(objects={"h1": tree}, aliases={},
                                    operations=({"kind": "mesh_bevel", "target": "h1", "parameters": {}},))
            ctx_m = SimpleNamespace(objects={"h1": mod_tree}, aliases={},
                                    operations=({"kind": "transform", "target": "h1", "parameters": {}},))
            self.assertTrue(action_budget._mesh_limit_exempt(ctx_t, tree))
            self.assertFalse(action_budget._mesh_limit_exempt(ctx_b, tree))
            self.assertFalse(action_budget._mesh_limit_exempt(ctx_m, mod_tree))


class ZeroLossToolReachabilityTests(unittest.TestCase):
    """End-to-end verification that NO MCP mode silently hides or dead-ends callable Angelo tools."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="v400-zeroloss-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = self.root / "state"
        self.state.mkdir()
        self.client = AppRegistry(self.state).connect("claude_code")
        self.blend = self.root / "scene.blend"
        self.blend.write_bytes(SAMPLE_BLEND)

    def test_headless_mode_studio_enum_auto_open_discovery_and_call_tool_reachability(self):
        from angelo_agent import studio_profiles
        h = external_mcp_tools.app_tools("headless")
        by_name = {t["name"]: t for t in h["tools"]}
        self.assertIn("angelo_call_tool", by_name)
        self.assertEqual(
            by_name["angelo_action_catalog_search"]["inputSchema"]["properties"]["studios"]["items"]["enum"],
            list(studio_profiles.PROFILE_ORDER),
        )
        self.assertIn("family_index=true", h["instructions"])
        self.assertIn("angelo_call_tool", h["instructions"])

        srv = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="headless")
        srv._background_worker_factory = lambda p, environ=None: _MockWorker(p, environ=environ)
        self.addCleanup(srv.end_sessions)

        # 1. scope=TOOL in headless returns ONLY headless-callable tools, annotates unlisted ones with call_via,
        #    and returns actionable headless redirects for GUI-only queries (sculpt, python).
        cat_chk = srv.call(1, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "game_ready", "limit": 6}})
        self.assertFalse(cat_chk["isError"], cat_chk)
        sc_chk = cat_chk["structuredContent"]
        self.assertEqual(sc_chk["mode"], "headless")
        m_gr = next(m for m in sc_chk["matches"] if m["name"] == "angelo_game_ready_check")
        self.assertEqual(m_gr["call_via"], "angelo_call_tool")

        cat_sculpt = srv.call(2, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "sculpt", "limit": 6}})
        self.assertFalse(cat_sculpt["isError"], cat_sculpt)
        sc_sculpt = cat_sculpt["structuredContent"]
        self.assertFalse(any(m["name"].startswith("angelo_sculpt_") for m in sc_sculpt["matches"]))
        self.assertTrue(sc_sculpt.get("unavailable_in_mode"), sc_sculpt)
        self.assertIn("sculpt_layer_ops", sc_sculpt["unavailable_in_mode"][0]["use_instead"])

        cat_py = srv.call(3, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "execute_python", "limit": 6}})
        self.assertFalse(any(m["name"] == "angelo_execute_python" for m in cat_py["structuredContent"]["matches"]))
        self.assertTrue(cat_py["structuredContent"].get("unavailable_in_mode"))

        # 2. angelo_call_tool invokes unlisted background-runnable tools (with zero-lifecycle auto-open + discovery hint!).
        with mock.patch.dict(os.environ, {"ANGELO_MCP_WORKDIR": str(self.root)}):
            r_api = srv.call(4, {"name": "angelo_call_tool", "arguments": {"tool": "angelo_blender_api", "arguments": {"domain": "RNA", "name": "Object"}}})
        self.assertFalse(r_api["isError"], r_api)
        so = r_api["structuredContent"]["session_opened"]
        self.assertTrue(so["auto_opened"] and so["default_blank"])
        self.assertEqual(so["discovery"]["available_studios"], list(studio_profiles.PROFILE_ORDER))

        # 3. angelo_call_tool refuses GUI-only tools, recursive self-calls, and NEVER_FOR_APPS.
        for bad_tool in ("angelo_execute_python", "angelo_sculpt_batch", "angelo_send", "angelo_part_open"):
            r_bad = srv.call(5, {"name": "angelo_call_tool", "arguments": {"tool": bad_tool, "arguments": {}}})
            self.assertTrue(r_bad["isError"], bad_tool)
            self.assertEqual(r_bad["structuredContent"]["code"], "not_available", bad_tool)
            self.assertTrue(r_bad["structuredContent"].get("use_instead"), bad_tool)
        r_rec = srv.call(6, {"name": "angelo_call_tool", "arguments": {"tool": "angelo_call_tool", "arguments": {}}})
        self.assertTrue(r_rec["isError"])
        r_never = srv.call(7, {"name": "angelo_call_tool", "arguments": {"tool": "angelo_write_file", "arguments": {"path": "x", "content": "y"}}})
        self.assertTrue(r_never["isError"])

    def test_unified_server_mcp_call_tool_reaches_server_jobs_and_background_tools(self):
        from angelo_server_mcp_unified import UnifiedServerBridge
        from angelo_agent import studio_profiles
        calls = []

        def fake_srv(tool, args, base_url, **kw):
            calls.append((tool, dict(args)))
            if tool == "angelo_server_session_create":
                return {"ok": True, "session_id": "srv-u1"}
            if tool == "angelo_server_session_tool":
                return {"ok": True, "ran": args["tool"], "args": args.get("arguments")}
            if tool == "angelo_server_submit_job":
                return {"ok": True, "job_id": "job-42", "op": args.get("op")}
            if tool == "angelo_server_session_manage":
                return {"ok": True, "action": args.get("action"), "session_id": args.get("session_id")}
            return {"ok": True}

        bridge = UnifiedServerBridge(fake_srv)
        # 1. scope=TOOL in unified server mode includes server-only tools + background tools with call_via.
        cat_job = bridge.call("angelo_action_catalog_search", {"scope": "TOOL", "query": "submit_job", "limit": 6}, "http://127.0.0.1:1")
        self.assertEqual(cat_job["mode"], "server-unified")
        m_job = next(m for m in cat_job["matches"] if m["name"] == "angelo_server_submit_job")
        self.assertEqual(m_job["call_via"], "angelo_call_tool")

        # 2. angelo_call_tool runs unlisted background-runnable tools via session_tool (auto-opening blank session + discovery).
        r_chk = bridge.call("angelo_call_tool", {"tool": "angelo_game_ready_check", "arguments": {}}, "http://127.0.0.1:1")
        self.assertTrue(r_chk["ok"], r_chk)
        self.assertEqual(r_chk["ran"], "angelo_game_ready_check")
        self.assertEqual(r_chk["session_opened"]["discovery"]["available_studios"], list(studio_profiles.PROFILE_ORDER))

        # 3. angelo_call_tool reaches remote server-only async job & session park/wake (auto-filling active session_id).
        r_job = bridge.call("angelo_call_tool", {"tool": "angelo_server_submit_job", "arguments": {"op": "cloth_sim", "payload": {}}}, "http://127.0.0.1:1")
        self.assertEqual(r_job["job_id"], "job-42")
        r_park = bridge.call("angelo_call_tool", {"tool": "angelo_server_session_manage", "arguments": {"action": "park"}}, "http://127.0.0.1:1")
        self.assertEqual(r_park["session_id"], "srv-u1")

        # 4. GUI-only tools refused cleanly with redirect hint.
        r_gui = bridge.call("angelo_call_tool", {"tool": "angelo_sculpt_batch", "arguments": {}}, "http://127.0.0.1:1")
        self.assertFalse(r_gui["ok"])
        self.assertEqual(r_gui["code"], "not_available")
        self.assertIn("sculpt_layer_ops", r_gui["use_instead"])

    def test_compact_deferred_and_full_modes_filter_never_for_apps_and_reach_all_unlisted_tools(self):
        for mode in ("compact", "deferred"):
            srv = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode=mode)
            listed = {t["name"] for t in external_mcp_tools.app_tools(mode)["tools"]}
            self.assertIn("angelo_call_tool", listed, mode)

            # NEVER_FOR_APPS tools must never leak in scope=TOOL.
            cat_wf = srv.call(1, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "write_file", "limit": 10}})
            self.assertFalse(any(m["name"] == "angelo_write_file" for m in cat_wf["structuredContent"]["matches"]), mode)

            # Unlisted DIRECT/AGENT/PART tools ARE discoverable via scope=TOOL with call_via='angelo_call_tool'.
            cat_sculpt = srv.call(2, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "sculpt_batch", "limit": 6}})
            m_sc = next(m for m in cat_sculpt["structuredContent"]["matches"] if m["name"] == "angelo_sculpt_batch")
            self.assertEqual(m_sc["call_via"], "angelo_call_tool", mode)

            if mode == "compact":
                cat_part = srv.call(3, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "part_open", "limit": 6}})
                m_pt = next(m for m in cat_part["structuredContent"]["matches"] if m["name"] == "angelo_part_open")
                self.assertEqual(m_pt["call_via"], "angelo_call_tool")
                cat_stop = srv.call(4, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "angelo_stop", "limit": 6}})
                m_st = next(m for m in cat_stop["structuredContent"]["matches"] if m["name"] == "angelo_stop")
                self.assertEqual(m_st["call_via"], "angelo_call_tool")
            else:
                cat_q = srv.call(3, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "angelo_query", "limit": 6}})
                m_q = next(m for m in cat_q["structuredContent"]["matches"] if m["name"] == "angelo_query")
                self.assertEqual(m_q["call_via"], "angelo_call_tool")

            # angelo_call_tool delegates cleanly into direct/agent dispatch and refuses NEVER_FOR_APPS.
            with mock.patch.object(srv, "direct", return_value={"content": [{"type": "text", "text": "{}"}], "structuredContent": {"ok": True}, "isError": False}) as m_dir:
                r_ok = srv.call(5, {"name": "angelo_call_tool", "arguments": {"tool": "angelo_sculpt_batch", "arguments": {"ops": []}}})
                self.assertFalse(r_ok["isError"], mode)
                self.assertEqual(m_dir.call_args.args[1], "angelo_sculpt_batch")
            r_bad = srv.call(6, {"name": "angelo_call_tool", "arguments": {"tool": "angelo_write_file", "arguments": {}}})
            self.assertTrue(r_bad["isError"], mode)

        # Full mode includes AGENT/PART tools, excludes NEVER_FOR_APPS, and omits call_via.
        srv_full = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="full")
        cat_full = srv_full.call(7, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "part_open", "limit": 6}})
        m_fp = next(m for m in cat_full["structuredContent"]["matches"] if m["name"] == "angelo_part_open")
        self.assertNotIn("call_via", m_fp)
        cat_full_wf = srv_full.call(8, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "write_file", "limit": 6}})
        self.assertFalse(any(m["name"] == "angelo_write_file" for m in cat_full_wf["structuredContent"]["matches"]))

        # Server-legacy (/v1/catalog) mode filters out NEVER_FOR_APPS & GUI-only tools, includes angelo_server_*,
        # and annotates background session tools with call_via='angelo_server_session_tool'.
        from angelo_agent import mcp_tool_routing
        legacy_ctx = mcp_tool_routing.mode_tool_catalog_context("legacy", server_legacy=True)
        leg_chk = v330_tools_registry.search_tool_catalog(query="game_ready", limit=6, tool_context=legacy_ctx)
        m_leg = next(m for m in leg_chk["matches"] if m["name"] == "angelo_game_ready_check")
        self.assertEqual(m_leg["call_via"], "angelo_server_session_tool")
        leg_srv = v330_tools_registry.search_tool_catalog(query="submit_job", limit=6, tool_context=legacy_ctx)
        m_srv = next(m for m in leg_srv["matches"] if m["name"] == "angelo_server_submit_job")
        self.assertNotIn("call_via", m_srv)
        leg_sculpt = v330_tools_registry.search_tool_catalog(query="sculpt", limit=6, tool_context=legacy_ctx)
        self.assertFalse(any(m["name"].startswith("angelo_sculpt_") for m in leg_sculpt["matches"]))
        self.assertTrue(leg_sculpt.get("unavailable_in_mode"))
        # Server-legacy redirects must NEVER mention angelo_call_tool or angelo_export_file.
        for q in ("sculpt", "execute_python", "part_open", "send", "render"):
            lr = v330_tools_registry.search_tool_catalog(query=q, limit=6, tool_context=legacy_ctx)
            for item in lr.get("unavailable_in_mode") or ():
                self.assertNotIn("angelo_call_tool", item.get("use_instead", ""), q)
                self.assertNotIn("angelo_export_file", item.get("use_instead", ""), q)
        # Server-unified & server-legacy expose real server-only tools (cloth_sim, blockout_video, etc.) and omit session_chat.
        for is_u, is_l in ((True, False), (False, True)):
            ctx = mcp_tool_routing.mode_tool_catalog_context("headless" if is_u else "legacy",
                                                             server_unified=is_u, server_legacy=is_l)
            names = {m["name"] for m in v330_tools_registry.search_tool_catalog(query="cloth_sim", limit=6, tool_context=ctx)["matches"]}
            self.assertIn("angelo_cloth_sim", names)
            chat_res = v330_tools_registry.search_tool_catalog(query="session_chat", limit=6, tool_context=ctx)
            if is_u:
                self.assertFalse(any(m["name"] == "angelo_server_session_chat" for m in chat_res["matches"]))

    def test_unified_server_nested_shapes_security_dirty_recovery_and_standalone(self):
        import angelo_server_mcp
        import angelo_server_mcp_unified as uni
        from angelo_server_mcp_unified import UnifiedServerBridge

        work = self.root / "work"
        work.mkdir()
        src_blend = work / "hero.blend"
        src_blend.write_bytes(SAMPLE_BLEND)

        # 1. Realistic nested AngeloHTTPServer response shapes: {session:{session_id}} & {result:{download_url}}.
        seen = []
        def nested_srv(tool, args, base_url, **kw):
            seen.append((tool, dict(args)))
            if tool == "angelo_server_session_create":
                return {"ok": True, "session": {"session_id": "srv-nested-1", "preview_url": "http://127.0.0.1:1/p"}}
            if tool == "angelo_server_session_tool":
                return {"ok": True, "result": {"ran": args["tool"]}}
            if tool == "angelo_server_session_export":
                return {"ok": True, "result": {"download_url": "/v1/sessions/srv-nested-1/files/hero.glb", "bytes": 12}}
            if tool == "angelo_server_download":
                out = Path(args["output_path"])
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"glTF\x02\x00\x00\x00\x0c\x00\x00\x00")
                return {"ok": True, "output_path": str(out), "bytes": 12}
            if tool == "angelo_server_session_close":
                return {"ok": True, "closed": True}
            return {"ok": True}

        with mock.patch.dict(os.environ, {"ANGELO_MCP_WORKDIR": str(work)}):
            bridge = UnifiedServerBridge(nested_srv)
            # Invalid studio pre-validation fails BEFORE creating a remote session!
            r_bad_st = bridge.call("angelo_open_file", {"file": str(src_blend), "studios": ["totally_bogus"]}, "http://127.0.0.1:1")
            self.assertFalse(r_bad_st["ok"])
            self.assertEqual(seen, [])

            # Open -> mutate via angelo_call_tool -> dirty blocks silent reopen -> export downloads locally -> close saves!
            r_open = bridge.call("angelo_open_file", {"file": str(src_blend)}, "http://127.0.0.1:1")
            self.assertTrue(r_open["ok"], r_open)
            self.assertEqual(r_open["session_id"], "srv-nested-1")
            r_mut = bridge.call("angelo_call_tool", {"tool": "angelo_create_cube", "arguments": {"name": "Box"}}, "http://127.0.0.1:1")
            self.assertTrue(r_mut["ok"], r_mut)
            r_busy = bridge.call("angelo_open_file", {"file": str(work / "other.blend")}, "http://127.0.0.1:1")
            self.assertFalse(r_busy["ok"])
            self.assertEqual(r_busy["code"], "busy")
            r_exp = bridge.call("angelo_export_file", {"output": "out/hero.glb", "format": "GLB"}, "http://127.0.0.1:1")
            self.assertTrue(r_exp["ok"], r_exp)
            self.assertTrue((work / "out" / "hero.glb").is_file())
            r_cls = bridge.call("angelo_close_file", {}, "http://127.0.0.1:1")
            self.assertTrue(r_cls["ok"], r_cls)
            self.assertTrue(r_cls["saved_to"])

            # Auto-opened blank session gets local workdir so export & close-save work (not discarded!).
            bridge2 = UnifiedServerBridge(nested_srv)
            r_auto = bridge2.call("angelo_call_tool", {"tool": "angelo_cloth_sim", "arguments": {}}, "http://127.0.0.1:1")
            self.assertTrue(r_auto["ok"], r_auto)
            r_aexp = bridge2.call("angelo_export_file", {"output": "auto.glb", "format": "GLB"}, "http://127.0.0.1:1")
            self.assertTrue(r_aexp["ok"], r_aexp)
            self.assertTrue((work / "auto.glb").is_file())
            r_acls = bridge2.call("angelo_close_file", {}, "http://127.0.0.1:1")
            self.assertTrue(r_acls["ok"] and r_acls["saved_to"], r_acls)
            self.assertTrue((work / "angelo_session.blend").is_file())

            # Security: angelo_call_tool("angelo_server_download") enforces confinement, overwrite=False default, & symlink check.
            bridge3 = UnifiedServerBridge(nested_srv)
            for bad_out in ("../escape.glb", str(self.root / "outside.glb")):
                r_esc = bridge3.call("angelo_call_tool", {"tool": "angelo_server_download",
                                                          "arguments": {"download_url": "/v1/sessions/s1/files/a.glb", "output_path": bad_out}}, "http://127.0.0.1:1")
                self.assertFalse(r_esc["ok"], bad_out)
                self.assertEqual(r_esc["code"], "invalid", bad_out)
            existing = work / "already.glb"
            existing.write_bytes(b"keep")
            r_ow0 = bridge3.call("angelo_call_tool", {"tool": "angelo_server_download",
                                                      "arguments": {"download_url": "/v1/sessions/s1/files/a.glb", "output_path": "already.glb"}}, "http://127.0.0.1:1")
            self.assertFalse(r_ow0["ok"])
            r_ow1 = bridge3.call("angelo_call_tool", {"tool": "angelo_server_download",
                                                      "arguments": {"download_url": "/v1/sessions/s1/files/a.glb", "output_path": "already.glb", "overwrite": True}}, "http://127.0.0.1:1")
            self.assertTrue(r_ow1["ok"], r_ow1)

            # Symlink escape rejected on both unified download and raw _download_artifact.
            outside_dir = self.root / "outside_dir"
            outside_dir.mkdir()
            sym_dir = work / "sym"
            try:
                sym_dir.symlink_to(outside_dir, target_is_directory=True)
            except OSError:
                sym_dir = None
            if sym_dir is not None:
                r_sym = bridge3.call("angelo_call_tool", {"tool": "angelo_server_download",
                                                          "arguments": {"download_url": "/v1/sessions/s1/files/a.glb", "output_path": "sym/pwn.glb"}}, "http://127.0.0.1:1")
                self.assertFalse(r_sym["ok"])
                dl_sym = angelo_server_mcp._download_artifact(
                    "http://127.0.0.1:1", "/v1/sessions/s1/files/a.glb", str(sym_dir / "pwn.glb"),
                )
                self.assertFalse(dl_sym["ok"])
                self.assertEqual(dl_sym["error_code"], "READ_ONLY")

            # Fail-closed unified dispatch_rpc: raw angelo_server_download / session_close CANNOT bypass UnifiedServerBridge!
            with mock.patch.object(angelo_server_mcp, "handle_tool_call", side_effect=AssertionError("must not fall through")):
                rpc_resp = angelo_server_mcp.dispatch_rpc(
                    {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                     "params": {"name": "angelo_server_download", "arguments": {"download_url": "/v1/sessions/s1/files/a.glb", "output_path": "/tmp/x"}}},
                    "http://127.0.0.1:1", mode="unified", bridge=bridge3,
                )
            self.assertTrue(rpc_resp["result"]["isError"])
            self.assertEqual(rpc_resp["result"]["structuredContent"]["code"], "not_available")

            # Dead remote session clears wedged bridge state cleanly -> subsequent open succeeds.
            dead_calls = {"n": 0}
            def dead_srv(tool, args, base_url, **kw):
                if tool == "angelo_server_session_create":
                    dead_calls["n"] += 1
                    return {"ok": True, "session": {"session_id": f"srv-live-{dead_calls['n']}"}}
                if tool == "angelo_server_session_tool" and args.get("session_id") == "srv-live-1":
                    return {"ok": False, "error": "Session is closed", "http_status": 404}
                return {"ok": True}
            bridge4 = UnifiedServerBridge(dead_srv)
            self.assertTrue(bridge4.call("angelo_open_file", {"file": str(src_blend)}, "http://127.0.0.1:1")["ok"])
            r_lost = bridge4.call("angelo_query", {"queries": [{"kind": "SUMMARY"}]}, "http://127.0.0.1:1")
            self.assertFalse(r_lost["ok"])
            self.assertEqual(r_lost["code"], "session_lost")
            self.assertIsNone(bridge4.session_id)
            self.assertTrue(bridge4.call("angelo_open_file", {"file": str(src_blend)}, "http://127.0.0.1:1")["ok"])

            # Standalone mode (without addons_core): non-dict arguments no TypeError, bg_direct works, catalog passes mode='unified'.
            cat_seen = []
            def standalone_srv(tool, args, base_url, **kw):
                cat_seen.append((tool, dict(args)))
                if tool == "angelo_server_session_create":
                    return {"ok": True, "session": {"session_id": "srv-sa"}}
                if tool == "angelo_server_session_tool":
                    return {"ok": True, "ran": args["tool"]}
                if tool == "angelo_server_catalog":
                    return {"ok": True, "matches": [], "mode": args.get("mode")}
                return {"ok": True}
            with mock.patch.object(uni, "_ADDONS_CORE", self.root / "nonexistent_addons"):
                sb = UnifiedServerBridge(standalone_srv)
                r_bad_a = sb.call("angelo_call_tool", {"tool": "angelo_game_ready_check", "arguments": [1, 2]}, "http://127.0.0.1:1")
                self.assertFalse(r_bad_a["ok"])
                self.assertEqual(r_bad_a["code"], "invalid")
                r_ok_bg = sb.call("angelo_call_tool", {"tool": "angelo_game_ready_check", "arguments": {}}, "http://127.0.0.1:1")
                self.assertTrue(r_ok_bg["ok"] and r_ok_bg["ran"] == "angelo_game_ready_check")
                r_cat = sb.call("angelo_action_catalog_search", {"scope": "TOOL", "query": "sculpt"}, "http://127.0.0.1:1")
                self.assertEqual(r_cat["mode"], "unified")
                self.assertTrue(any(t == "angelo_server_catalog" and a.get("mode") == "unified" for t, a in cat_seen))

    def test_audit_hardening_meta_coercion_python_refusal_headless_schemas_and_worker_ops(self):
        from angelo_agent import context_budget, server_worker_session
        # 1. Desktop angelo_call_tool: forwards _meta.progressToken, coerces JSON-object string, rejects control/bidi & execute_python.
        srv_c = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="compact")
        captured = {}
        def fake_direct(identity, name, arguments, params):
            captured.update(name=name, arguments=arguments, params=params)
            return {"content": [{"type": "text", "text": "{}"}], "structuredContent": {"ok": True}, "isError": False}
        with mock.patch.object(srv_c, "direct", side_effect=fake_direct):
            r_meta = srv_c.call(11, {
                "name": "angelo_call_tool",
                "arguments": {"tool": "angelo_sculpt_batch", "arguments": '{"ops": []}'},
                "_meta": {"progressToken": "tok-42"},
            })
        self.assertFalse(r_meta["isError"], r_meta)
        self.assertEqual(captured["name"], "angelo_sculpt_batch")
        self.assertEqual(captured["arguments"], {"ops": []})
        self.assertEqual(captured["params"].get("_meta"), {"progressToken": "tok-42"})
        for bad in ("angelo_query\x7f", "angelo_query\u202e", "angelo query"):
            r_ctl = srv_c.call(12, {"name": "angelo_call_tool", "arguments": {"tool": bad, "arguments": {}}})
            self.assertTrue(r_ctl["isError"], repr(bad))
            self.assertEqual(r_ctl["structuredContent"]["code"], "invalid")
        r_nan = srv_c.call(13, {"name": "angelo_call_tool", "arguments": {"tool": "angelo_sculpt_batch", "arguments": '{"x": NaN}'}})
        self.assertTrue(r_nan["isError"])
        # execute_python cannot be proxied through angelo_call_tool (protects MCP client per-tool deny lists).
        r_py_c = srv_c.call(14, {"name": "angelo_call_tool", "arguments": {"tool": "angelo_execute_python", "arguments": {"code": "1"}}})
        self.assertTrue(r_py_c["isError"])
        self.assertEqual(r_py_c["structuredContent"]["code"], "refused")

        # 2. Headless scope=TOOL: exact headless schemas, text summary [via angelo_call_tool] & redirects, batch compaction intact,
        #    and pure catalog angelo_scene_program honors scope=TOOL with mode filtering!
        srv_h = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="headless")
        r_job_s = srv_h.call(20, {"name": "angelo_action_catalog_search",
                                  "arguments": {"scope": "TOOL", "query": "angelo_job_start", "include_schema": True}})
        m_job = next(m for m in r_job_s["structuredContent"]["matches"] if m["name"] == "angelo_job_start")
        self.assertEqual(m_job["inputSchema"]["properties"]["kind"]["enum"], ["RENDER_STILL"])
        r_gr = srv_h.call(21, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "game_ready"}})
        self.assertIn("[via angelo_call_tool]", r_gr["content"][0]["text"])
        r_sc = srv_h.call(22, {"name": "angelo_action_catalog_search", "arguments": {"scope": "TOOL", "query": "sculpt"}})
        self.assertIn("sculpt_layer_ops", r_sc["content"][0]["text"])
        r_batch = srv_h.call(23, {"name": "angelo_action_catalog_search",
                                  "arguments": {"scope": "TOOL", "queries": ["game_ready", "sculpt", "write_file"], "limit": 6}})
        self.assertFalse(r_batch["isError"], r_batch)
        res_map = r_batch["structuredContent"]["results"]
        self.assertIsInstance(res_map, dict)
        self.assertEqual(set(res_map.keys()), {"game_ready", "sculpt", "write_file"})
        # Pure catalog program honors scope=TOOL with headless filtering!
        r_prog = srv_h.call(24, {"name": "angelo_scene_program", "arguments": {
            "mode": "APPLY",
            "operations": [{"kind": "action_catalog_search", "parameters": {"scope": "TOOL", "query": "sculpt", "limit": 6}}],
        }})
        self.assertFalse(r_prog["isError"], r_prog)
        op_res = r_prog["structuredContent"]["operation_results"][0]["result"]
        self.assertEqual(op_res["mode"], "headless")
        self.assertFalse(any(m["name"].startswith("angelo_sculpt_") for m in op_res["matches"]))

        # 3. Pre-session $res_N stored in default_store() is sliceable inside an open BackgroundSession!
        from angelo_agent import coding_agent_dispatch
        ref_id = context_budget.default_store().stash({"items": list(range(20))}, tag="catalog")
        fake_sess = SimpleNamespace(environ={}, target=self.blend, client=SimpleNamespace())
        sc_code, _sc_msg, sc_out, _hp = coding_agent_dispatch.dispatch_background_call(
            fake_sess, "angelo_query", {"queries": [{"kind": "SLICE", "ref": ref_id, "path": "items", "offset": 2, "limit": 3}]},
        )
        self.assertEqual(sc_code, "ok", sc_out)
        self.assertEqual(sc_out["results"][0]["data"]["value"], [2, 3, 4])

        # 4. server_worker_session.op_session_tool handles angelo_job_start(RENDER_STILL) through REAL render_still_in_worker
        #    (exercising h_shim.gpu for EEVEE and h_shim.ui.state_directory for staging, plus overwrite/attach_thumbnail/minutes cap!).
        noop = lambda *a, **k: {}
        kw_ops = dict(op_scene_program_fn=noop, op_blockout_render_fn=noop, op_cloth_sim_fn=noop,
                      op_mesh_to_hair_fn=noop, op_batch_rig_export_fn=noop)
        gpu_calls = []
        fake_host = SimpleNamespace(ensure_gpu=lambda: gpu_calls.append("gpu"))
        out_png = self.root / "renders" / "r.png"
        fake_scene = SimpleNamespace(
            camera=SimpleNamespace(name="Cam"),
            render=SimpleNamespace(
                engine="BLENDER_EEVEE", resolution_x=64, resolution_y=64, resolution_percentage=100,
                use_multiview=False, use_compositing=False, use_sequencer=False,
                image_settings=SimpleNamespace(file_format="PNG", use_preview=False),
            ),
            eevee=SimpleNamespace(taa_render_samples=8),
            cycles=SimpleNamespace(samples=8, time_limit=0.0),
        )
        fake_window = SimpleNamespace(scene=fake_scene)
        fake_bpy = SimpleNamespace(ops=SimpleNamespace(render=SimpleNamespace()))
        def fake_render_exec(host, req):
            # Call the exact attributes worker_render.py:368 and :371 touch!
            host.gpu(req)
            st_dir = Path(host.ui.state_directory())
            self.assertTrue(st_dir.is_dir())
            out_png.parent.mkdir(parents=True, exist_ok=True)
            out_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24)
            return {"ok": True, "status": "done", "kind": "RENDER_STILL", "output_path": str(out_png),
                    "thumbnail_jpeg_b64": "/9j/4AAQSkZJRg==",
                    "format": "PNG", "width": 64, "height": 64, "bytes": 32, "engine": "BLENDER_EEVEE", "seconds": 0.1}
        with mock.patch("angelo_agent.worker_render.render_still_in_worker", side_effect=fake_render_exec) as m_ren:
            res_job = server_worker_session.op_session_tool(
                fake_host, fake_bpy, fake_window,
                {"tool": "angelo_job_start", "arguments": {
                    "kind": "RENDER_STILL", "output": "renders/r.png", "samples": 8,
                    "overwrite": True, "attach_thumbnail": True, "minutes": 3.0, "file": "ignored.blend",
                }},
                self.root, [self.root], **kw_ops,
            )
            # Default minutes (omitted) is capped to 240s (<300s worker job_timeout); custom max_still_seconds=90 caps to 90s!
            server_worker_session.op_session_tool(
                fake_host, fake_bpy, fake_window,
                {"tool": "angelo_job_start", "arguments": {"kind": "RENDER_STILL", "output": "renders/r2.png"}},
                self.root, [self.root], **kw_ops,
            )
            server_worker_session.op_session_tool(
                fake_host, fake_bpy, fake_window,
                {"tool": "angelo_job_start", "max_still_seconds": 90.0, "arguments": {"kind": "RENDER_STILL", "output": "renders/r3.png"}},
                self.root, [self.root], **kw_ops,
            )
        self.assertTrue(res_job["ok"])
        self.assertEqual(res_job["relative_path"], "renders/r.png")
        self.assertNotIn("png_b64", res_job)  # Compact 512px thumbnail_jpeg_b64 only (never 2x raw multi-MiB PNG!).
        self.assertIn("thumbnail_jpeg_b64", res_job)
        self.assertEqual(gpu_calls, ["gpu", "gpu", "gpu"])
        self.assertEqual(m_ren.call_args_list[0].args[1]["budget_seconds"], 180.0)
        self.assertEqual(m_ren.call_args_list[1].args[1]["budget_seconds"], 240.0)
        self.assertEqual(m_ren.call_args_list[2].args[1]["budget_seconds"], 90.0)
        self.assertTrue(m_ren.call_args_list[0].args[1]["overwrite"])
        # _extract_typed_images strips thumbnail_jpeg_b64 as image/jpeg, while _extract_images stays backwards-compatible [b64]!
        import angelo_server_mcp
        cleaned_j, imgs_j = angelo_server_mcp._extract_typed_images(res_job)
        self.assertNotIn("thumbnail_jpeg_b64", cleaned_j)
        self.assertEqual(imgs_j, [("/9j/4AAQSkZJRg==", "image/jpeg")])
        _cl_compat, imgs_compat = angelo_server_mcp._extract_images({"png_b64": "AAA", "images_b64": ["BBB"]})
        self.assertEqual(imgs_compat, ["AAA", "BBB"])
        # GPU routing + FrameError safety + server 4-min render cap + remote import bounds validation!
        from angelo_agent import external_cli_protocol, server_gpu_pool, server_worker
        self.assertTrue(server_gpu_pool.is_gpu_routed_tool("angelo_job_start", {"kind": "RENDER_STILL"}))
        sent_frames = []
        class _OversizeEndpoint:
            def __init__(self): self.calls = 0
            def send(self, frame):
                self.calls += 1
                if self.calls == 1: raise external_cli_protocol.FrameError("frame > 8 MiB")
                sent_frames.append(frame)
        fake_w = object.__new__(server_worker.ServerWorkerHost)
        fake_w.endpoint = _OversizeEndpoint()
        fake_w.unhealthy = False
        fake_w._handle = lambda item: {"ok": True, "huge": "x"}
        fake_w._dispatch_one({"seq": 7})
        self.assertEqual(sent_frames[0]["response"]["error_code"], "LIMIT_EXCEEDED")
        with self.assertRaises(ValueError):
            server_worker_session.op_session_tool(
                fake_host, fake_bpy, fake_window,
                {"tool": "angelo_job_start", "arguments": {"kind": "RENDER_STILL", "output": "r.png", "minutes": 5.0}},
                self.root, [self.root], **kw_ops,
            )
        with self.assertRaises(ValueError):
            server_worker_session.op_session_tool(
                fake_host, fake_bpy, fake_window,
                {"tool": "angelo_job_start", "arguments": {"kind": "RENDER_ANIMATION", "output": "a.mp4"}},
                self.root, [self.root], **kw_ops,
            )

        # 5. 8 long ~30-char queries in batch scope=TOOL compaction preserve 'results' dict & accurate summary text!
        long_qs = [
            "game_ready_mesh_validation_check", "sculpt_brush_remesh_detail_tool",
            "render_cycles_still_output_job", "export_glb_fbx_unreal_pipeline",
            "hair_curves_groom_vroid_anime", "write_file_local_disk_forbidden",
            "skeleton_armature_rig_check_op", "blender_rna_api_documentation",
        ]
        r_big_batch = srv_h.call(25, {"name": "angelo_action_catalog_search", "arguments": {
            "scope": "TOOL", "queries": long_qs, "limit": 6,
        }})
        self.assertFalse(r_big_batch["isError"], r_big_batch)
        self.assertIsInstance(r_big_batch["structuredContent"].get("results"), dict)
        self.assertEqual(len(r_big_batch["structuredContent"]["results"]), 8)
        self.assertNotIn("Found 0/0 callable tools for ''", r_big_batch["content"][0]["text"])

        # 6. $gres_N vs $res_N prefix isolation: pre-session global stash NEVER collides with session $res_1!
        fresh_sess = SimpleNamespace(environ={}, target=self.blend, client=SimpleNamespace())
        sess_st = coding_agent_dispatch.session_store(fresh_sess)
        s_ref = sess_st.stash({"from": "session"}, tag="q")
        g_ref = context_budget.default_store().stash({"from": "global"}, tag="cat")
        self.assertTrue(s_ref.startswith("$res_"))
        self.assertTrue(g_ref.startswith("$gres_"))
        _, _, out_s, _ = coding_agent_dispatch.dispatch_background_call(
            fresh_sess, "angelo_query", {"queries": [{"kind": "SLICE", "ref": s_ref, "path": "from"}]},
        )
        _, _, out_g, _ = coding_agent_dispatch.dispatch_background_call(
            fresh_sess, "angelo_query", {"queries": [{"kind": "SLICE", "ref": g_ref, "path": "from"}]},
        )
        self.assertEqual(out_s["results"][0]["data"]["value"], "session")
        self.assertEqual(out_g["results"][0]["data"]["value"], "global")
        # Evicted/missing $res_999 must NEVER silently return a $gres_ entry!
        _, _, out_miss, _ = coding_agent_dispatch.dispatch_background_call(
            fresh_sess, "angelo_query", {"queries": [{"kind": "SLICE", "ref": "$res_999", "path": "from"}]},
        )
        self.assertFalse(out_miss["results"][0]["ok"])

    def test_real_angelo_server_handler_e2e_open_import_render_bad_job_catalog_and_close(self):
        """End-to-end test routing UnifiedServerBridge -> angelo_server_mcp -> REAL AngeloServerHandler routes."""
        import email.message
        import threading
        import angelo_server
        import angelo_server_mcp
        import angelo_server_mcp_unified as uni
        from angelo_agent import cas_chunk_sync, frame_store
        from angelo_agent.server_pool_worker import stage_inline_inputs

        srv_ws = self.root / "server_ws"
        srv_ws.mkdir()
        client_work = self.root / "client_work"
        client_work.mkdir()
        src_blend = client_work / "scene.blend"
        src_blend.write_bytes(SAMPLE_BLEND)
        imp_glb = client_work / "prop.glb"
        imp_glb.write_bytes(b"glTF\x02\x00\x00\x00\x0c\x00\x00\x00")

        # Real session object backed by real stage_inline_inputs + real session_dir on disk (no Blender process needed).
        tool_log = []
        class _FakeSession:
            def __init__(self, sid, ws_root):
                self.session_id = sid
                self.session_dir = (ws_root / f"session-{sid}").resolve()
                self.session_dir.mkdir(parents=True, exist_ok=True)
                self.closed = False
            def summary(self):
                return {"session_id": self.session_id, "preview_url": None, "preview_version": 1, "closed": self.closed}
            def run_tool(self, tool_name, arguments, *, refresh_preview=True):
                args = dict(arguments or {})
                if tool_name == "angelo_import_file" and args.get("_staged_upload_path"):
                    args = stage_inline_inputs(args, self.session_dir)
                    staged = self.session_dir / args["input_glb"]
                    assert staged.is_file() and staged.read_bytes().startswith(b"glTF")
                    tool_log.append((tool_name, args))
                    return {"ok": True, "result": {"imported": staged.name}}
                if tool_name == "angelo_job_start":
                    rel = str(args.get("output") or "render.png")
                    p = (self.session_dir / rel).resolve()
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
                    tool_log.append((tool_name, args))
                    return {"ok": True, "result": {"output_path": str(p), "relative_path": rel, "format": "PNG", "bytes": 40}}
                if tool_name == "angelo_scene_program" and args.get("trigger_422_not_found"):
                    return {"ok": False, "error": "Object 'Ghost' not found", "error_code": "NOT_FOUND"}
                tool_log.append((tool_name, args))
                return {"ok": True, "result": {"tool": tool_name}}
            def export(self, export_format="GLB", output_path=None, target=None, selection_only=False):
                fname = output_path or f"out.{export_format.lower()}"
                p = self.session_dir / fname
                p.write_bytes(SAMPLE_BLEND if export_format == "BLEND" else b"glTF\x02\x00\x00\x00\x0c\x00\x00\x00")
                return {"ok": True, "result": {"relative_path": fname, "bytes": p.stat().st_size}}
            def close(self, keep_workspace=False):
                self.closed = True
                return {"ok": True, "closed": True}

        class _FakeSessions:
            def __init__(self, ws_root):
                self.ws_root = ws_root
                self._map = {}
            def create(self, *a, **kw):
                sid = f"s-real-{len(self._map) + 1}"
                s = _FakeSession(sid, self.ws_root)
                self._map[sid] = s
                return s
            def get(self, sid): return self._map.get(sid)
            def close_session(self, sid, remove_workspace=True, **kw):
                s = self._map.pop(sid, None)
                if s is None: return False
                s.close(keep_workspace=not remove_workspace)
                return True
            def delete(self, sid, keep_workspace=False):
                return self.close_session(sid, keep_workspace=keep_workspace)
            def list_summaries(self): return [s.summary() for s in self._map.values()]
            def status(self): return {"active": len(self._map)}

        fake_pool = SimpleNamespace(workspace_root=str(srv_ws), health=lambda: {"ok": True})
        fake_http_srv = SimpleNamespace(
            server_address=("127.0.0.1", 8420),
            bind_loopback=True, auth_token="", pool=fake_pool, jobs=angelo_server.AsyncJobManager(fake_pool),
            mode="both", sessions=_FakeSessions(srv_ws), allow_request_agent_token=False,
            max_upload_bytes=angelo_server.MAX_UPLOAD_BYTES,
            cas_store=cas_chunk_sync.CasChunkStore(srv_ws / "_cas_chunks"),
            frame_store=frame_store.FrameStore(srv_ws / "_frame_store"),
            _conform_engines={}, _conform_lock=threading.Lock(), _uploads_lock=threading.Lock(), _closing=False,
        )
        self.addCleanup(fake_http_srv.jobs.close)

        def inproc_http_raw(base_url, path, method="GET", body_bytes=None, token="", extra_headers=None, **kw):
            h = object.__new__(angelo_server.AngeloServerHandler)
            h.server = fake_http_srv
            h.path = path
            h.command = method
            h.client_address = ("127.0.0.1", 0)
            h.request_version = "HTTP/1.1"
            h.close_connection = False
            hdrs = email.message.Message()
            hdrs["Host"] = "127.0.0.1:8420"
            if body_bytes is not None:
                hdrs["Content-Length"] = str(len(body_bytes))
            for k, v in (extra_headers or {}).items():
                hdrs[k] = str(v)
            h.headers = hdrs
            h.rfile = io.BytesIO(body_bytes or b"")
            h.wfile = io.BytesIO()
            status_box = [200]
            h.send_response = lambda code, msg=None: status_box.__setitem__(0, int(code))
            h.send_header = lambda k, v: None
            h.end_headers = lambda: None
            getattr(h, f"do_{method}")()
            raw = h.wfile.getvalue()
            if status_box[0] >= 400:
                try: err_obj = json.loads(raw.decode("utf-8"))
                except Exception: err_obj = {"error": raw.decode("utf-8", "replace")}
                return None, {"ok": False, "status": status_box[0], **({k: v for k, v in err_obj.items() if k != "ok"})}
            return raw, None

        with mock.patch.dict(os.environ, {"ANGELO_MCP_WORKDIR": str(client_work)}), \
             mock.patch.object(angelo_server_mcp, "_http_raw", side_effect=inproc_http_raw):
            bridge = uni.UnifiedServerBridge(angelo_server_mcp.handle_tool_call)
            # 1. Pure-catalog angelo_scene_program in unified mode: NO session opened, filtered server-unified tools!
            r_pcat = bridge.call("angelo_scene_program", {
                "mode": "APPLY",
                "operations": [{"kind": "action_catalog_search", "parameters": {"scope": "TOOL", "query": "sculpt"}}],
            }, "http://127.0.0.1:8420")
            self.assertIsNone(bridge.session_id)
            op0 = r_pcat["operation_results"][0]["result"]
            self.assertEqual(op0["mode"], "server-unified")
            self.assertFalse(any(m["name"].startswith("angelo_sculpt_") for m in op0["matches"]))

            # 2. Open real .blend (CAS upload -> /v1/sessions -> nested {session:{session_id}}!).
            r_open = bridge.call("angelo_open_file", {"file": str(src_blend)}, "http://127.0.0.1:8420")
            self.assertTrue(r_open["ok"], r_open)
            sid = r_open["session_id"]
            self.assertEqual(sid, "s-real-1")

            # 3. Remote angelo_import_file: CAS upload -> upload_id -> stage_inline_inputs into session_dir!
            r_imp = bridge.call("angelo_import_file", {"file": str(imp_glb)}, "http://127.0.0.1:8420")
            self.assertTrue(r_imp["ok"], r_imp)
            self.assertEqual(r_imp["result"]["imported"], "_uploaded_scene.glb")

            # 4. Remote angelo_job_start(RENDER_STILL) -> server attaches download_url -> bridge downloads locally!
            r_ren = bridge.call("angelo_job_start", {
                "kind": "RENDER_STILL", "output": "shots/hero.png", "overwrite": False, "attach_thumbnail": True,
            }, "http://127.0.0.1:8420")
            self.assertTrue(r_ren["ok"], r_ren)
            self.assertTrue((client_work / "shots" / "hero.png").is_file())

            # 5. Mistyped job_id (404 NOT_FOUND "Job not found") AND HTTP 422 tool NOT_FOUND MUST NOT wipe live dirty session!
            r_bad_job = bridge.call("angelo_call_tool", {
                "tool": "angelo_server_job_status", "arguments": {"job_id": "nonexistent-job"},
            }, "http://127.0.0.1:8420")
            self.assertFalse(r_bad_job["ok"])
            self.assertEqual(bridge.session_id, sid)
            self.assertTrue(bridge._dirty)

            r_422 = bridge.call("angelo_scene_program", {
                "mode": "APPLY", "operations": [], "trigger_422_not_found": True,
            }, "http://127.0.0.1:8420")
            self.assertFalse(r_422["ok"])
            self.assertEqual(bridge.session_id, sid)

            # 6. Standalone batch queries over REAL /v1/catalog?mode=unified&queries=[...] works!
            with mock.patch.object(uni, "_ADDONS_CORE", self.root / "nonexistent_addons"):
                sb = uni.UnifiedServerBridge(angelo_server_mcp.handle_tool_call)
                r_bcat = sb.call("angelo_action_catalog_search", {
                    "scope": "TOOL", "queries": ["game_ready", "sculpt"], "compact": True,
                }, "http://127.0.0.1:8420")
                self.assertTrue(r_bcat.get("batch"), r_bcat)
                self.assertEqual(set(r_bcat["results"].keys()), {"game_ready", "sculpt"})
                self.assertEqual(r_bcat["results"]["game_ready"]["mode"], "server-unified")

            # 7. Cross-platform security guards: Windows NTFS ADS ':', strict overwrite bool, private angelo-agent dir.
            with self.assertRaises(ValueError):
                uni.resolve_confined_output(client_work, "out.glb:stream")
            r_ow_str = bridge.call("angelo_call_tool", {
                "tool": "angelo_server_download",
                "arguments": {"download_url": "/v1/sessions/s1/files/a.glb", "output_path": "x.glb", "overwrite": "false"},
            }, "http://127.0.0.1:8420")
            self.assertFalse(r_ow_str["ok"])
            priv_dir = self.root / "cfg" / "angelo-agent"
            priv_dir.mkdir(parents=True)
            with self.assertRaises(ValueError):
                with mock.patch.object(uni, "_ADDONS_CORE", self.root / "nonexistent_addons"):
                    uni._reject_private_path(priv_dir / "keys.json")
            custom_sd = self.root / "custom_state_dir"
            custom_sd.mkdir()
            with mock.patch.dict(os.environ, {"ANGELO_STATE_DIR": str(custom_sd)}):
                with self.assertRaises(ValueError):
                    uni._reject_private_path(custom_sd / "secret.blend")
            # Unified angelo_close_file advertises discard=true; local headless does NOT advertise discard and rejects discard=true!
            close_tool = next(t for t in bridge.tools() if t["name"] == "angelo_close_file")
            self.assertIn("discard", close_tool["inputSchema"]["properties"])
            local_close = next(t for t in external_mcp_tools.app_tools("headless")["tools"] if t["name"] == "angelo_close_file")
            self.assertNotIn("discard", local_close["inputSchema"]["properties"])
            srv_loc = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="headless")
            r_loc_disc = srv_loc.call(33, {"name": "angelo_close_file", "arguments": {"discard": True}})
            self.assertTrue(r_loc_disc["isError"])
            self.assertEqual(r_loc_disc["structuredContent"]["code"], "invalid")
            # server_worker_session.op_session_tool("angelo_import_file") forwards format/scale/max_objects/max_vertices!
            from angelo_agent import server_worker_session
            noop = lambda *a, **k: {}
            kw_ops = dict(op_scene_program_fn=noop, op_blockout_render_fn=noop, op_cloth_sim_fn=noop,
                          op_mesh_to_hair_fn=noop, op_batch_rig_export_fn=noop)
            with mock.patch("angelo_agent.worker_import.import_into_scene", return_value={"ok": True}) as m_imp:
                server_worker_session.op_session_tool(
                    SimpleNamespace(), SimpleNamespace(), SimpleNamespace(),
                    {"tool": "angelo_import_file", "arguments": {
                        "input_glb": imp_glb.name, "format": "GLB", "scale": 2.5, "max_objects": 50, "max_vertices": 5000,
                    }},
                    client_work, [client_work], **kw_ops,
                )
            self.assertEqual(m_imp.call_args.kwargs, {"asset_format": "GLB", "scale": 2.5, "max_objects": 50, "max_vertices": 5000})
            for bad_imp in ({"input_glb": imp_glb.name, "scale": 0}, {"input_glb": imp_glb.name, "max_vertices": 999_999_999}):
                with self.assertRaises(ValueError):
                    server_worker_session.op_session_tool(
                        SimpleNamespace(), SimpleNamespace(), SimpleNamespace(),
                        {"tool": "angelo_import_file", "arguments": bad_imp}, client_work, [client_work], **kw_ops,
                    )

            # 8. Close saves dirty .blend back locally and closes cleanly!
            r_cls = bridge.call("angelo_close_file", {}, "http://127.0.0.1:8420")
            self.assertTrue(r_cls["ok"], r_cls)
            self.assertTrue(Path(r_cls["saved_to"]).is_file())
            self.assertIsNone(bridge.session_id)

            # 9. Close retry recovery: if save-back succeeds then remote close fails once, retrying close succeeds (no FILE_EXISTS deadlock)!
            flaky = {"fail_once": True}
            def flaky_close(tool, args, base_url, **kw):
                if tool == "angelo_server_session_close" and flaky["fail_once"]:
                    flaky["fail_once"] = False
                    return {"ok": False, "error": "transient 503"}
                return angelo_server_mcp.handle_tool_call(tool, args, base_url, **kw)
            b_retry = uni.UnifiedServerBridge(flaky_close)
            self.assertTrue(b_retry.call("angelo_open_file", {"file": str(src_blend)}, "http://127.0.0.1:8420")["ok"])
            self.assertTrue(b_retry.call("angelo_scene_program", {"mode": "APPLY", "operations": []}, "http://127.0.0.1:8420")["ok"])
            r_c1 = b_retry.call("angelo_close_file", {}, "http://127.0.0.1:8420")
            self.assertFalse(r_c1["ok"])
            self.assertTrue(r_c1.get("saved_to"))
            r_c2 = b_retry.call("angelo_close_file", {}, "http://127.0.0.1:8420")
            self.assertTrue(r_c2["ok"], r_c2)
            self.assertIsNone(b_retry.session_id)

            # 10. Dirty auto-opened session with NO writable work_dir refuses silent discard unless discard=True!
            with mock.patch.object(uni, "_safe_default_work_dir", return_value=None):
                b_nowd = uni.UnifiedServerBridge(angelo_server_mcp.handle_tool_call)
                self.assertTrue(b_nowd.call("angelo_scene_program", {"mode": "APPLY", "operations": []}, "http://127.0.0.1:8420")["ok"])
                r_ref = b_nowd.call("angelo_close_file", {}, "http://127.0.0.1:8420")
                self.assertFalse(r_ref["ok"])
                self.assertEqual(r_ref["code"], "save_failed")
                r_disc = b_nowd.call("angelo_close_file", {"discard": True}, "http://127.0.0.1:8420")
                self.assertTrue(r_disc["ok"], r_disc)

            # 11. discard=True unblocks closing even when save_target already exists on disk!
            stuck_blend = client_work / "stuck_new.blend"
            b_stuck = uni.UnifiedServerBridge(angelo_server_mcp.handle_tool_call)
            self.assertTrue(b_stuck.call("angelo_open_file", {"file": str(stuck_blend)}, "http://127.0.0.1:8420")["ok"])
            stuck_blend.write_bytes(SAMPLE_BLEND)  # Collision created externally before close!
            r_col = b_stuck.call("angelo_close_file", {}, "http://127.0.0.1:8420")
            self.assertFalse(r_col["ok"])
            self.assertEqual(r_col["code"], "save_failed")
            r_unstick = b_stuck.call("angelo_close_file", {"discard": True}, "http://127.0.0.1:8420")
            self.assertTrue(r_unstick["ok"] and r_unstick["discarded"], r_unstick)
            self.assertIsNone(b_stuck.session_id)


if __name__ == "__main__":
    unittest.main()
