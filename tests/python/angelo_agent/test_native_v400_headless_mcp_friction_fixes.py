# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the 3 Headless MCP friction fixes (cross-platform, zero-bpy, NO_NUMPY_OK):

1. Plain live object name resolution + field/kind aliases + smart SLICE unwrapping in angelo_query / angelo_measure.
2. Default blank scene auto-open in --mode headless and unified angelo-server bridge + tight wire-budget instructions.
3. Inline post-commit mesh_summary telemetry + single-call export_glb / export_path & APVM export_glb() / render_still().
"""

import sys
from pathlib import Path

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)
import suite_isolation  # noqa: F401, E402

import io
import json
import os
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = REPO_ROOT / "scripts" / "addons_core"
SCRIPTS_ANGELO = REPO_ROOT / "scripts" / "angelo"
for _p in (str(ADDONS_CORE), str(SCRIPTS_ANGELO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from angelo_agent import (  # noqa: E402
    apvm_lite,
    context_budget,
    external_mcp,
    external_mcp_tools,
    headless_fast_path,
    headless_mcp_contract,
    headless_read_helpers,
    headless_zero_lifecycle,
    measure_tool_ops,
    measure_tool_spec,
    query_tool_ops,
    query_tool_spec,
)
from angelo_agent.external_clients import AppRegistry  # noqa: E402

EPOCH = "a" * 32
H1, H2 = f"scn:{EPOCH}:1", f"scn:{EPOCH}:2"
REV1 = "1" * 64
SAMPLE_BLEND = b"BLENDER-v503" + b"\x00" * 64


def _eye4():
    return [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def _box_mesh(x0, x1, y0, y1, z0, z1, *, mat_name=None):
    verts = [
        SimpleNamespace(co=(x0, y0, z0)), SimpleNamespace(co=(x1, y0, z0)),
        SimpleNamespace(co=(x1, y1, z0)), SimpleNamespace(co=(x0, y1, z0)),
        SimpleNamespace(co=(x0, y0, z1)), SimpleNamespace(co=(x1, y0, z1)),
        SimpleNamespace(co=(x1, y1, z1)), SimpleNamespace(co=(x0, y1, z1)),
    ]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    polys = [SimpleNamespace(vertices=f) for f in faces]
    edges_set = set()
    for f in faces:
        for i in range(4):
            u, v = f[i], f[(i + 1) % 4]
            edges_set.add((u, v) if u <= v else (v, u))
    edges = [SimpleNamespace(vertices=e) for e in sorted(edges_set)]
    mats = [SimpleNamespace(name=mat_name)] if mat_name else []
    return SimpleNamespace(vertices=verts, polygons=polys, edges=edges, materials=mats)


def _fake_obj(name, uid, mesh=None, *, obj_type="MESH"):
    return SimpleNamespace(
        name=name, session_uid=uid, type=obj_type, data=mesh, matrix_world=_eye4(),
        bound_box=[(0, 0, 0)] * 8, modifiers=[],
    )


def _fake_sq(obj_map, exec_fn=None):
    mod = SimpleNamespace()
    mod.MAX_OBJECTS = 20000
    mod.SceneQueryError = type("SceneQueryError", (RuntimeError,), {})
    mod._main_thread = lambda: None
    mod.document_epoch = lambda: EPOCH
    mod.object_handle = lambda o: f"scn:{EPOCH}:{o.session_uid}"
    mod.resolve_object = lambda _w, h: obj_map[h]
    mod.object_revision = lambda _w, _o: REV1
    mod.execute = exec_fn or (lambda *_a, **_k: {})
    return mod


class _MockWorker:
    def __init__(self, part_path, environ=None):
        self.part = Path(part_path)
        self.environ = environ
        self._alive = False
        self.ready = {"ok": True, "layout": {"revision": 0, "objects": []}}
        self.calls = []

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
        self.calls.append((op, dict(fields)))
        if op == "switch_part":
            self.part = Path(fields["part"])
            return {"ok": True, "layout": {"revision": 0, "objects": []}}
        if op == "vet_source":
            return {"vetted_in_worker": True, "linked_libraries": [], "external_paths": [], "relative_paths": []}
        if op == "save":
            self.part.write_bytes(SAMPLE_BLEND)
            st = os.stat(self.part)
            return {"value": str(self.part), "saved_identity": [st.st_dev, st.st_ino], "layout": {"revision": 1}, "revision": 1}
        if op == "execute":
            return {"result": {"ok": True, "read_only": True, "results": [{"id": "q0", "kind": "SUMMARY", "ok": True, "data": {"object_count": 0}}]}}
        return {"value": True}


class Fix1ReadTargetsAliasesAndSliceTests(unittest.TestCase):
    def test_plain_object_name_and_field_alias_validation_and_confinement(self):
        q = query_tool_spec.validate_query("angelo_query", {"queries": [
            {"kind": "object", "target": "BevelCube", "fields": ["TOPOLOGY", "BBOX", "mods", "mats"]},
            {"kind": "OBJECT", "targets": ["BevelCube", H2], "fields": ["TOPOLOGY", "MESH"]},
            {"kind": "RELATIONSHIPS", "target": "BevelCube", "fields": ["parents", "mods", "mats"]},
        ]})
        self.assertEqual(q["queries"][0]["kind"], "OBJECT")
        self.assertEqual(q["queries"][0]["target"], "BevelCube")
        self.assertEqual(q["queries"][0]["fields"], ["MESH", "TRANSFORM", "MODIFIERS", "MATERIALS"])
        # Alias collision ("TOPOLOGY" + "MESH") cleanly deduplicates to ["MESH"]
        self.assertEqual(q["queries"][1]["fields"], ["MESH"])
        self.assertEqual(q["queries"][2]["fields"], ["PARENT", "MODIFIER", "MATERIAL"])

        m = measure_tool_spec.validate_measure("angelo_measure", {"measurements": [
            {"kind": "bbox", "target": "BevelCube"},
            {"kind": "watertight", "target": "BevelCube"},
            {"kind": "dims", "target": "BevelCube"},
            {"kind": "surface_area", "target": "BevelCube"},
        ]})
        self.assertEqual([x["kind"] for x in m["measurements"]], ["BOUNDS", "MANIFOLD", "DIMENSIONS", "AREA"])

        # Security / fail-closed rejection: paths, control chars, malformed handles, unresolved aliases, unknown fields
        for bad_target in ("", "   ", "../Cube", "dir/Cube", "dir\\Cube", "scn:bad", "$missing", "Cube\x00"):
            with self.subTest(bad_target=bad_target):
                with self.assertRaises(ValueError):
                    query_tool_spec.validate_query("angelo_query", {"queries": [{"kind": "OBJECT", "target": bad_target}]})
                with self.assertRaises(ValueError):
                    measure_tool_spec.validate_measure("angelo_measure", {"measurements": [{"kind": "VOLUME", "target": bad_target}]})
        with self.assertRaises(ValueError):
            query_tool_spec.validate_query("angelo_query", {"queries": [{"kind": "OBJECT", "target": "Cube", "fields": ["NOT_A_FIELD"]}]})
        with self.assertRaises(ValueError):
            query_tool_spec.validate_query("angelo_query", {"queries": [{"kind": "OBJECT", "target": "Cube", "fields": ["MESH", "MESH"]}]})

    def test_live_plain_name_resolution_and_ambiguity_refusal_in_query_and_measure(self):
        import angelo_agent as _pkg
        cube = _fake_obj("BevelCube", 1, _box_mesh(-2.0, 2.0, -0.5, 0.5, -1.5, 1.5, mat_name="BrushedSteel"))
        other = _fake_obj("Cylinder", 2, _box_mesh(0.0, 1.0, 0.0, 1.0, 0.0, 1.0))
        window = SimpleNamespace(scene=SimpleNamespace(name="Scene", frame_current=1, objects=[cube, other]),
                                 view_layer=SimpleNamespace(depsgraph=None, objects=SimpleNamespace(active=cube, selected=[])))
        seen_sq_args = []
        def fake_exec(_w, tool_name, args):
            seen_sq_args.append((tool_name, args))
            return {"object": args["object"], "name": "BevelCube", "type": "MESH", "object_revision": REV1,
                    "revision_exact": True, "sections": {"MESH": {"vertices": 8, "faces": 6}}}
        fake_sq = _fake_sq({H1: cube, H2: other}, exec_fn=fake_exec)
        with mock.patch.dict(sys.modules, {"angelo_agent.scene_queries": fake_sq}), \
             mock.patch.object(_pkg, "scene_queries", fake_sq, create=True):
            qres = query_tool_ops.execute(window, {"queries": [
                {"id": "q_obj", "kind": "OBJECT", "target": "BevelCube", "fields": ["TOPOLOGY", "BBOX"]},
                {"id": "q_miss", "kind": "OBJECT", "target": "NoSuchObject", "fields": ["MESH"]},
            ]})
            mres = measure_tool_ops.execute(window, {"measurements": [
                {"id": "m_vol", "kind": "VOLUME", "target": "BevelCube"},
                {"id": "m_wt", "kind": "WATERTIGHT", "target": "BevelCube"},
                {"id": "m_same", "kind": "GAP_OVERLAP", "target": "BevelCube", "target_b": H1},
            ]})
        # Plain name resolved to canonical handle H1 before calling scene_queries!
        self.assertEqual(seen_sq_args[0][1]["object"], H1)
        self.assertEqual(seen_sq_args[0][1]["sections"], ["MESH", "TRANSFORM"])
        self.assertTrue(qres["results"][0]["ok"])
        self.assertFalse(qres["results"][1]["ok"])
        self.assertIn("not found", qres["results"][1]["error"])
        # Measure results carry canonical handle H1 and reject same-object pair (name vs handle)
        self.assertTrue(mres["results"][0]["ok"])
        self.assertEqual(mres["results"][0]["data"]["target"], H1)
        self.assertAlmostEqual(mres["results"][0]["data"]["volume"], 12.0, places=3)
        self.assertTrue(mres["results"][1]["ok"] and mres["results"][1]["data"]["is_closed"])
        self.assertFalse(mres["results"][2]["ok"])

        # Ambiguous duplicate name fails closed!
        dup_a, dup_b = _fake_obj("Dup", 1), _fake_obj("Dup", 2)
        dup_win = SimpleNamespace(scene=SimpleNamespace(name="Scene", objects=[dup_a, dup_b]))
        with mock.patch.dict(sys.modules, {"angelo_agent.scene_queries": _fake_sq({H1: dup_a, H2: dup_b})}), \
             mock.patch.object(_pkg, "scene_queries", _fake_sq({H1: dup_a, H2: dup_b}), create=True):
            with self.assertRaises(Exception) as ctx:
                headless_read_helpers.resolve_read_target(dup_win, "Dup")
            self.assertIn("matches 2", str(ctx.exception))

    def test_slice_smart_unwrap_multi_bracket_regex_and_exact_budget_hints(self):
        store = context_budget.SessionResultStore()
        payload = {
            "ok": True,
            "results": [{
                "id": "q0", "kind": "OBJECT", "ok": True,
                "data": {
                    "name": "BevelCube",
                    "sections": {
                        "MODIFIERS": [{"name": "Bevel", "width": 0.1}, {"name": "Solidify", "thickness": 0.05}],
                        "MESH": {"vertices": 24, "faces": 26, "huge_blob": "x" * 5000},
                    },
                },
            }],
        }
        ref = store.stash(payload, tag="angelo_query")
        # Exact error patterns observed in neon4_6way_results.json now succeed transparently!
        s_mod = store.slice_ref(ref, "results[0].data.modifiers")
        self.assertTrue(s_mod["ok"], s_mod)
        self.assertEqual(s_mod["resolved_path"], "results[0].data.sections.MODIFIERS")
        self.assertEqual(s_mod["value"][0]["name"], "Bevel")

        s_mesh = store.slice_ref(ref, "results[0].data.mesh")
        self.assertTrue(s_mesh["ok"], s_mesh)
        self.assertEqual(s_mesh["resolved_path"], "results[0].data.sections.MESH")

        s_topo = store.slice_ref(ref, "results[0].data.topology")
        self.assertTrue(s_topo["ok"], s_topo)
        self.assertEqual(s_topo["resolved_path"], "results[0].data.sections.MESH")

        # Multi-bracket path with index THEN slice (previously broken by naive ':' substring check!)
        s_slice = store.slice_ref(ref, "results[0].data.modifiers[0:1]")
        self.assertTrue(s_slice["ok"], s_slice)
        self.assertEqual(len(s_slice["value"]), 1)
        self.assertEqual(s_slice["value"][0]["name"], "Bevel")

        # Schema properties unwrap (Task 3 pattern)
        cat_ref = store.stash({"matches": [{"kind": "node_graph_patch", "parameters_schema": {"properties": {"steps": {"type": "array"}}}}]})
        s_steps = store.slice_ref(cat_ref, "matches[0].parameters_schema.steps")
        self.assertTrue(s_steps["ok"], s_steps)
        self.assertEqual(s_steps["value"], {"type": "array"})

        # compact_payload_to_budget emits exact index [0] (never literal [i]) and section SLICE paths
        compacted = context_budget.compact_payload_to_budget(payload, tag="angelo_query", max_bytes=1200, store=store)
        encoded = json.dumps(compacted)
        self.assertNotIn("[i]", encoded)
        self.assertIn("results[0].data.sections.MESH", encoded)


class Fix2DefaultBlankAutoOpenAndBudgetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="v400-friction-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = self.root / "state"
        self.state.mkdir()
        self.client = AppRegistry(self.state).connect("claude_code")
        self.blend = self.root / "existing.blend"
        self.blend.write_bytes(SAMPLE_BLEND)

    def test_headless_default_blank_auto_open_and_untouched_replacement(self):
        srv = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="headless")
        started = []
        class _TrackedWorker(_MockWorker):
            def start(self):
                super().start()
                started.append(self)
        srv._background_worker_factory = lambda p, environ=None: _TrackedWorker(p, environ)
        self.addCleanup(srv.end_sessions)

        # Calling angelo_query WITHOUT angelo_open_file auto-opens a blank scene in ANGELO_MCP_WORKDIR!
        with mock.patch.dict(os.environ, {"ANGELO_MCP_WORKDIR": str(self.root)}):
            res = srv.call(1, {"name": "angelo_query", "arguments": {"queries": [{"kind": "SUMMARY"}]}})
        self.assertFalse(res["isError"], res)
        self.assertEqual(len(started), 1)
        so = res["structuredContent"]["session_opened"]
        self.assertTrue(so["auto_opened"] and so["default_blank"])
        self.assertEqual(Path(so["file"]).parent, self.root)

        # Untouched auto-default session is cleanly replaced if caller later calls explicit angelo_open_file!
        opened = srv.call(2, {"name": "angelo_open_file", "arguments": {"file": str(self.blend), "mode": "background"}})
        self.assertFalse(opened["isError"], opened)
        self.assertEqual(len(started), 2)
        self.assertFalse(started[0].alive())
        self.assertTrue(started[1].alive())

        # Expired background session must NEVER silently auto-reopen (preserves safety guard).
        srv._clear_background(srv._get_background())
        with mock.patch.dict(os.environ, {"ANGELO_MCP_WORKDIR": str(self.root)}):
            after_exp = srv.call(3, {"name": "angelo_query", "arguments": {"queries": [{"kind": "SUMMARY"}]}})
        self.assertTrue(after_exp["isError"])
        self.assertEqual(after_exp["structuredContent"]["code"], "no_file")

    def test_unified_server_bridge_auto_opens_blank_session_and_supports_export_glb(self):
        import angelo_server_mcp_unified as unified
        calls = []
        def fake_srv(tool, args, base_url, **_kw):
            calls.append((tool, dict(args)))
            if tool == "angelo_server_session_create":
                return {"ok": True, "session_id": "sid_auto_1"}
            if tool == "angelo_server_session_tool":
                return {"ok": True, "status": "committed", "mesh_summary": [{"name": "Cube", "handle": "o1", "tris": 12}]}
            if tool == "angelo_server_session_export":
                return {"ok": True, "format": "GLB", "output_path": args.get("output_path"), "bytes": 512}
            if tool == "angelo_server_session_close":
                return {"ok": True}
            return {"ok": True}

        bridge = unified.UnifiedServerBridge(fake_srv)
        # First call WITHOUT angelo_open_file auto-creates remote blank session + runs export_glb!
        res = bridge.call("angelo_scene_program", {"operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}], "export_glb": "out.glb"}, "http://127.0.0.1:1")
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["session_opened"]["auto_opened"] and res["session_opened"]["default_blank"])
        self.assertEqual(res["post"]["export"]["output_path"], "out.glb")
        self.assertEqual([c[0] for c in calls], [
            "angelo_server_session_create", "angelo_server_session_tool", "angelo_server_session_export",
        ])

    def test_headless_wire_budgets_and_no_numpy_ok(self):
        h = external_mcp_tools.app_tools("headless")
        hs = headless_mcp_contract.build_headless_manifest_standalone()
        self.assertEqual(h, hs)
        total_bytes = len(json.dumps(h, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        inst_bytes = len(h["instructions"].encode("utf-8"))
        self.assertLessEqual(total_bytes, headless_mcp_contract.MAX_HEADLESS_CATALOG_BYTES)
        self.assertLessEqual(inst_bytes, headless_mcp_contract.MAX_HEADLESS_INSTRUCTIONS_BYTES)
        self.assertIn("mesh_summary", h["instructions"])
        self.assertIn("auto-opens", h["instructions"])
        self.assertIn("export_glb", h["instructions"])
        prog_props = {t["name"]: t["inputSchema"]["properties"] for t in h["tools"]}["angelo_scene_program"]
        self.assertIn("export_glb", prog_props)
        self.assertIn("export_path", prog_props)

        probe = (
            "import sys; sys.modules.update({'numpy': None, 'bpy': None, 'bmesh': None, 'mathutils': None});"
            f"sys.path.insert(0, {str(ADDONS_CORE)!r});"
            "from angelo_agent import headless_read_helpers, headless_zero_lifecycle, headless_mcp_contract, context_budget;"
            "assert headless_read_helpers.is_valid_read_target('BevelCube');"
            "print('NO_NUMPY_OK')"
        )
        proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)


class Fix3InlineMeshSummaryAndSingleCallExportTests(unittest.TestCase):
    def test_collect_mesh_summary_pure_python_and_compact_receipt_preservation(self):
        cube = _fake_obj("BevelCube", 1, _box_mesh(-2.0, 2.0, -0.5, 0.5, -1.5, 1.5, mat_name="BrushedSteel"))
        rows = headless_read_helpers.collect_mesh_summary([(cube, H1)], None, aliases={H1: "$cube"})
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["name"], "BevelCube")
        self.assertEqual(row["handle"], H1)
        self.assertEqual(row["alias"], "$cube")
        self.assertEqual((row["verts"], row["faces"], row["tris"]), (8, 6, 12))
        self.assertEqual(row["bbox"], [[-2.0, -0.5, -1.5], [2.0, 0.5, 1.5]])
        self.assertEqual(row["dims"], [4.0, 1.0, 3.0])
        self.assertTrue(row["watertight"])
        self.assertAlmostEqual(row["volume"], 12.0, places=3)
        self.assertEqual(row["materials"], ["BrushedSteel"])

        # Preserved intact through compact_program_receipt(detail="delta")!
        receipt = {
            "success": True, "status": "committed", "scene_changed": True,
            "mesh_summary": rows,
            "operation_results": [{"index": 0, "huge": "z" * 4000}],
        }
        compacted = context_budget.compact_program_receipt(receipt, detail="delta")
        self.assertEqual(compacted["mesh_summary"], rows)

    def test_top_level_export_glb_and_apvm_export_glb_render_still(self):
        clean, hp = headless_fast_path.extract_host_post_actions({
            "mode": "APPLY",
            "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}],
            "export_glb": "bevel_cube.glb",
        })
        self.assertNotIn("export_glb", clean)
        self.assertEqual(hp["export"], [{"output": "bevel_cube.glb", "format": "GLB", "overwrite": True}])
        self.assertFalse(hp["export_was_list"])

        with self.assertRaises(ValueError):
            headless_fast_path.extract_host_post_actions({"mode": "APPLY", "rollback": True, "export_glb": "a.glb"})

        prog = apvm_lite.compile_script_to_program(
            "c = box('BevelCube', (4, 1, 3)).bevel(0.08, 3)\nexport_glb('cube.glb')\nrender_still('cube.png', res=(512, 512), samples=16)\n"
        )
        self.assertEqual(prog["post"]["export"], {"output": "cube.glb", "format": "GLB", "overwrite": True})
        self.assertEqual(prog["post"]["render"]["output"], "cube.png")
        self.assertEqual(prog["post"]["render"]["resolution"], [512, 512])

        # Top-level export_glb also survives APVM script compilation
        prog2 = apvm_lite.compile_script_to_program("box('BevelCube', 2)", base_args={"export_glb": "top.glb"})
        self.assertEqual(prog2["export_glb"], "top.glb")

    def test_main_sigterm_flushes_end_sessions_cleanly(self):
        import signal
        if not hasattr(signal, "SIGTERM"):
            self.skipTest("SIGTERM unavailable on this platform")
        root = Path(tempfile.mkdtemp(prefix="v400-sigterm-")).resolve()
        self.addCleanup(shutil.rmtree, root, True)
        state = root / "state"
        state.mkdir()
        client = AppRegistry(state).connect("claude_code")
        ended = []

        class _FakeStdin:
            def __iter__(self):
                signal.raise_signal(signal.SIGTERM)
                return iter(())

        orig_end = external_mcp.Server.end_sessions

        def _spy_end(srv_self):
            ended.append(True)
            return orig_end(srv_self)

        with mock.patch.object(sys, "stdin", _FakeStdin()), \
             mock.patch.object(sys, "stdout", io.StringIO()), \
             mock.patch.object(sys, "stderr", io.StringIO()), \
             mock.patch.object(external_mcp.Server, "end_sessions", _spy_end):
            rc = external_mcp.main(["--client", client, "--state-dir", str(state), "--mode", "headless"])
        self.assertEqual(rc, 0)
        self.assertEqual(ended, [True])


if __name__ == "__main__":
    unittest.main()
