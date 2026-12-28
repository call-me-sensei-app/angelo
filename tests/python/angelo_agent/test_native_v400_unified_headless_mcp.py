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
        self.assertEqual(len(names), 11)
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

    def test_unified_angelo_server_mcp_exposes_identical_11_tools_saveback_and_confinement(self):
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
            "angelo_agent.headless_session_batch, angelo_agent.headless_worker_helpers, "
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


if __name__ == "__main__":
    unittest.main()
