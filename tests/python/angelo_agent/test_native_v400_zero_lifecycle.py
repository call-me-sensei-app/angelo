# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive unit tests for Pillar II: Zero-Lifecycle, RAM-Resident Defer-Save,
Multi-Camera post.render, Scoped $alias Rebinding, Fast Coercion, and Scene material_assign."""

import sys
from pathlib import Path
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)
import suite_isolation  # noqa: F401, E402  First: isolate from host provider logins.

import importlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock
import zlib

REPO_ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = REPO_ROOT / "scripts" / "addons_core"
if str(ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(ADDONS_CORE))

from angelo_agent import (  # noqa: E402
    external_mcp,
    headless_session_batch,
    headless_zero_lifecycle,
    identifiers,
    node_edit_spec,
    schema_dialects,
    tool_specs,
)
from angelo_agent.external_clients import AppRegistry  # noqa: E402

SAMPLE_BLEND = b"BLENDER-v503" + b"\x00" * 64


def _make_png(width=32, height=32):
    raw = b"".join(b"\x00" + (b"\x40\x80\xc0\xff" * width) for _ in range(height))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class _MockWorker:
    """Minimal cross-platform WorkerProcess double for zero-lifecycle tests."""

    def __init__(self, part_path, environ=None, *, dirty=True):
        self.part = Path(part_path)
        self.environ = environ
        self._alive = False
        self._dirty = dirty
        self.ready = {"ok": True, "layout": {"revision": 0, "objects": []}}
        self.requests = []
        self.saved_count = 0
        self._rev = 0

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
        if op == "vet_source":
            return {"vetted_in_worker": True, "linked_libraries": [], "external_paths": [], "relative_paths": []}
        if op == "save":
            if fields.get("if_dirty") and not self._dirty:
                return {"value": None}
            self.saved_count += 1
            self._dirty = False
            self._rev += 1
            self.part.write_bytes(SAMPLE_BLEND)
            st = os.stat(self.part)
            return {"value": str(self.part), "saved_identity": [st.st_dev, st.st_ino],
                    "layout": {"revision": self._rev}, "revision": self._rev}
        if op == "execute":
            return {"result": {"ok": True, "results": [{"kind": "SUMMARY", "data": {"objects": 0}}]}}
        return {"value": True}


class AutoOpenSessionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="v400-zlife-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.state = self.root / "state"
        self.state.mkdir()
        self.client = AppRegistry(self.state).connect("claude_code")
        self.blend_a = self.root / "scene_a.blend"
        self.blend_b = self.root / "scene_b.blend"
        self.blend_a.write_bytes(SAMPLE_BLEND)
        self.blend_b.write_bytes(SAMPLE_BLEND)

    def _make_server(self):
        srv = external_mcp.Server(self.client, self.state, stdout=io.StringIO(), mode="headless")
        workers = []
        def _factory(path, environ=None):
            w = _MockWorker(path, environ=environ)
            workers.append(w)
            return w
        srv._background_worker_factory = _factory
        self.addCleanup(srv.end_sessions)
        return srv, workers

    def test_auto_open_opens_reuses_switches_and_attaches_metadata(self):
        srv, workers = self._make_server()
        # 1. First call with file + studios auto-opens scene_a.blend and pops session keys.
        args = {"file": str(self.blend_a), "studios": ["cad"], "mode": "APPLY", "operations": []}
        cleaned, meta = headless_zero_lifecycle.maybe_auto_open_session(srv, "angelo_scene_program", args)
        self.assertNotIn("file", cleaned)
        self.assertNotIn("studios", cleaned)
        self.assertEqual(cleaned, {"mode": "APPLY", "operations": []})
        self.assertTrue(meta["ok"] and meta["auto_opened"] and not meta["reused"])
        self.assertEqual(meta["active_studios"], ["cad"])
        self.assertIn("studio_signatures", meta)
        self.assertEqual(len(workers), 1)
        self.assertIsNotNone(srv._get_background())

        # Attach summary into MCP tool receipt (structuredContent + JSON text block).
        receipt = {
            "content": [{"type": "text", "text": json.dumps({"status": "committed"})}],
            "structuredContent": {"status": "committed"},
            "isError": False,
        }
        attached = headless_zero_lifecycle.attach_auto_open_meta(receipt, meta)
        self.assertIn("session_opened", attached["structuredContent"])
        self.assertEqual(json.loads(attached["content"][-1]["text"])["session_opened"]["active_studios"], ["cad"])

        # 2. Second call on SAME .blend path reuses existing worker with zero reopen overhead!
        cleaned2, meta2 = headless_zero_lifecycle.maybe_auto_open_session(
            srv, "angelo_query", {"file": str(self.blend_a), "queries": [{"kind": "SUMMARY"}]},
        )
        self.assertEqual(cleaned2, {"queries": [{"kind": "SUMMARY"}]})
        self.assertTrue(meta2["ok"] and meta2["reused"] and not meta2["auto_opened"])
        self.assertEqual(len(workers), 1)

        # 3. Switching to scene_b.blend flushes dirty RAM state, closes scene_a, and opens scene_b.
        cleaned3, meta3 = headless_zero_lifecycle.maybe_auto_open_session(
            srv, "angelo_view", {"file": str(self.blend_b), "views": ["ISO"]},
        )
        self.assertEqual(cleaned3, {"views": ["ISO"]})
        self.assertTrue(meta3["ok"] and meta3["auto_opened"] and not meta3["reused"])
        self.assertGreaterEqual(workers[0].saved_count, 1)
        self.assertFalse(workers[0].alive())
        self.assertEqual(len(workers), 2)
        self.assertTrue(workers[1].alive())

    def test_auto_open_preserves_ang_json_import_asset_and_export_render_output(self):
        srv, workers = self._make_server()
        # .ang.json and .json program files MUST stay untouched for coding_agent_dispatch!
        for prog_file in ("scene.ang.json", "parts/chair.json"):
            orig = {"file": prog_file, "mode": "APPLY"}
            cleaned, meta = headless_zero_lifecycle.maybe_auto_open_session(srv, "angelo_scene_program", orig)
            self.assertIsNone(meta)
            self.assertEqual(cleaned, orig)
        # Non-.blend asset on angelo_import_file MUST stay untouched!
        imp = {"file": str(self.root / "chair.glb"), "scale": 1.0}
        cleaned_imp, meta_imp = headless_zero_lifecycle.maybe_auto_open_session(srv, "angelo_import_file", imp)
        self.assertIsNone(meta_imp)
        self.assertEqual(cleaned_imp, imp)
        self.assertEqual(len(workers), 0)

        # angelo_export_file and angelo_job_start MUST keep their own 'output' parameter!
        exp_clean, exp_meta = headless_zero_lifecycle.maybe_auto_open_session(
            srv, "angelo_export_file", {"file": str(self.blend_a), "output": "mesh.glb", "format": "GLB"},
        )
        self.assertTrue(exp_meta["ok"] and exp_meta["auto_opened"])
        self.assertEqual(exp_clean, {"output": "mesh.glb", "format": "GLB"})

        job_clean, job_meta = headless_zero_lifecycle.maybe_auto_open_session(
            srv, "angelo_job_start", {"file": str(self.blend_a), "kind": "RENDER_STILL", "output": "hero.png"},
        )
        self.assertTrue(job_meta["ok"] and job_meta["reused"])
        self.assertEqual(job_clean, {"kind": "RENDER_STILL", "output": "hero.png"})

    def test_auto_open_flag_gate_and_error_propagation(self):
        srv, workers = self._make_server()
        args = {"file": str(self.blend_a), "queries": [{"kind": "SUMMARY"}]}
        cleaned, meta = headless_zero_lifecycle.maybe_auto_open_session(
            srv, "angelo_query", args, environ={"ANGELO_P1_ZERO_LIFECYCLE": "0"},
        )
        self.assertIsNone(meta)
        self.assertEqual(cleaned, args)
        self.assertEqual(len(workers), 0)

        # Invalid relative path fails closed with error_result (never swallowed).
        _, err_meta = headless_zero_lifecycle.maybe_auto_open_session(
            srv, "angelo_query", {"file": "relative/scene.blend", "queries": [{"kind": "SUMMARY"}]},
        )
        self.assertFalse(err_meta["ok"])
        self.assertTrue(err_meta["error_result"]["isError"])


class DeferSavePolicyTests(unittest.TestCase):
    def test_should_defer_save_matrix(self):
        s = headless_zero_lifecycle.should_defer_save
        self.assertTrue(s({"mode": "APPLY", "operations": []}, environ={"ANGELO_P1_DEFER_SAVE": "1"}))
        self.assertFalse(s({"mode": "APPLY", "operations": []}, environ={"ANGELO_P1_DEFER_SAVE": "0"}))
        self.assertFalse(s({"mode": "APPLY", "operations": [], "post": {"save": True}}, environ={"ANGELO_P1_DEFER_SAVE": "1"}))
        self.assertFalse(s({"mode": "APPLY", "operations": [], "post": {"save": "out.blend"}}, environ={"ANGELO_P1_DEFER_SAVE": "1"}))
        self.assertTrue(s({"mode": "APPLY", "operations": [], "post": {"save": False}}, environ={"ANGELO_P1_DEFER_SAVE": "1"}))
        # post.export reads live Blender memory in worker -> still defers .blend write!
        self.assertTrue(s({"mode": "APPLY", "operations": [], "post": {"export": {"output": "a.glb"}}}, environ={"ANGELO_P1_DEFER_SAVE": "1"}))
        self.assertFalse(s({"mode": "PREVIEW", "operations": []}, environ={"ANGELO_P1_DEFER_SAVE": "1"}))
        self.assertFalse(s({"mode": "APPLY", "rollback": True, "operations": []}, environ={"ANGELO_P1_DEFER_SAVE": "1"}))
        self.assertFalse(s({"queries": []}, tool_name="angelo_query", environ={"ANGELO_P1_DEFER_SAVE": "1"}))

    def test_flush_deferred_save_if_dirty(self):
        calls = []
        class _Client:
            def __init__(self, dirty):
                self.dirty = dirty
                self.revision = 1
                self.last_call_saved = False
            def alive(self): return True
            def save(self, *, if_dirty=False):
                calls.append(if_dirty)
                if not self.dirty: return None
                self.dirty = False
                self.revision += 1
                return "/tmp/scene.blend"

        sess_dirty = SimpleNamespace(read_only=False, _closed=False, client=_Client(True), state_directory=None, client_label=None)
        res1 = headless_zero_lifecycle.flush_deferred_save_if_dirty(sess_dirty)
        self.assertEqual(res1, {"flushed": True, "saved_path": "/tmp/scene.blend", "revision": 2})
        self.assertTrue(sess_dirty.client.last_call_saved)
        self.assertEqual(calls, [True])
        # Second flush sees clean RAM state -> no disk write!
        res2 = headless_zero_lifecycle.flush_deferred_save_if_dirty(sess_dirty)
        self.assertEqual(res2, {"flushed": False, "saved_path": None, "reason": "clean"})
        # Read-only session never flushes.
        ro = SimpleNamespace(read_only=True, _closed=False, client=_Client(True))
        self.assertEqual(headless_zero_lifecycle.flush_deferred_save_if_dirty(ro)["reason"], "skipped")


class MultiCameraPostRenderTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="v400-mcam-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.target = self.root / "scene.blend"
        self.target.write_bytes(SAMPLE_BLEND)

    def test_normalize_post_renders_single_list_and_validation(self):
        norm = headless_zero_lifecycle.normalize_post_renders
        shots, was_list = norm({"path": "hero.png", "camera": "$cam_hero", "resolution": [1280, 720], "samples": 32})
        self.assertFalse(was_list)
        self.assertEqual(shots, [{"output": "hero.png", "camera": "$cam_hero", "resolution": [1280, 720], "samples": 32}])

        many, was_list2 = norm([
            {"output": "shot1.png", "camera": "$cam1", "format": "png"},
            {"path": "shot2.png", "camera": "Cam_Detail", "overwrite": True, "attach_thumbnail": False},
        ])
        self.assertTrue(was_list2)
        self.assertEqual(len(many), 2)
        self.assertEqual(many[0]["format"], "PNG")
        self.assertEqual(many[1]["output"], "shot2.png")

        with self.assertRaises(ValueError):
            norm([])
        with self.assertRaises(ValueError):
            norm([{"output": f"s{i}.png"} for i in range(9)])
        with self.assertRaises(ValueError):
            norm({"output": "a.png", "bogus": 1})
        with self.assertRaises(ValueError):
            norm([{"output": "a.png"}], environ={"ANGELO_P1_ZERO_LIFECYCLE": "0"})
        with self.assertRaises(ValueError):
            norm({"output": "a.png", "camera": "$cam"}, environ={"ANGELO_P1_ZERO_LIFECYCLE": "0"})

    def test_run_post_render_batch_single_sync_rpc_path(self):
        batch_calls = []
        cam1_h = "scn:" + "1" * 32 + ":10"
        cam2_h = "scn:" + "1" * 32 + ":11"

        def _render_stills_batch(prepared):
            batch_calls.append(prepared)
            out = []
            for item in prepared:
                p = self.root / item["relative_output"]
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(_make_png(32, 32))
                out.append({
                    "ok": True, "status": "done", "kind": "RENDER_STILL",
                    "output_path": str(p), "format": item["format"],
                    "width": 32, "height": 32, "bytes": p.stat().st_size,
                    "camera": item["camera"], "seconds": 0.05,
                })
            return {"renders": out}

        client = SimpleNamespace(
            session_aliases={"$cam1": cam1_h},
            table=None,
            render_stills_batch=_render_stills_batch,
            call=lambda tool, args, **kw: ("ok", "ok", {
                "results": [{"data": {"objects": [{"name": "Cam_Detail", "object": cam2_h}]}}],
            }),
        )
        sess = SimpleNamespace(target=self.target, _lock=threading.RLock(), client=client, state_directory=None, environ={})
        shots, was_list = headless_zero_lifecycle.normalize_post_renders([
            {"output": "renders/hero.png", "camera": "$cam1", "samples": 16},
            {"output": "renders/detail.png", "camera": "Cam_Detail", "samples": 24},
        ])
        res = headless_zero_lifecycle.run_post_render_batch(sess, {"status": "committed"}, shots, was_list=was_list)
        # Executed in ONE single-sync batch RPC!
        self.assertEqual(len(batch_calls), 1)
        self.assertEqual(batch_calls[0][0]["camera"], cam1_h)
        self.assertEqual(batch_calls[0][1]["camera"], cam2_h)
        self.assertTrue(res["post"]["ok"])
        self.assertIn("render", res["post"]["completed"])
        self.assertEqual(len(res["post"]["render"]), 2)
        self.assertEqual([r["job_id"] for r in res["post"]["render"]], ["j1", "j2"])
        self.assertEqual(res["job_id"], "j2")
        self.assertEqual(len(res["images"]), 2)

        # Path escape fails closed BEFORE reaching render_stills_batch!
        bad_res = headless_zero_lifecycle.run_post_render_batch(
            sess, {"status": "committed"}, [{"output": "../escape.png", "camera": "$cam1"}], was_list=True,
        )
        self.assertFalse(bad_res["post"]["ok"])
        self.assertEqual(bad_res["post"]["failed_step"], "render")
        self.assertEqual(len(batch_calls), 1)

    def test_run_post_render_batch_sequential_camera_switch_and_restore(self):
        orig_cam = "scn:" + "2" * 32 + ":1"
        cam_a = "scn:" + "2" * 32 + ":2"
        cam_b = "scn:" + "2" * 32 + ":3"
        switched_cams = []

        def _client_call(tool, args, **kw):
            if tool == "angelo_query":
                return "ok", "ok", {"results": [{"data": {"values": {"camera": orig_cam}}}]}
            if tool == "angelo_scene_program":
                val = args["operations"][0]["parameters"]["values"]["camera"]
                switched_cams.append((val, kw.get("defer_save")))
                return "ok", "ok", {"status": "committed"}
            return "invalid", "unexpected", {}

        client = SimpleNamespace(session_aliases={"$cam_a": cam_a, "$cam_b": cam_b}, table=None, call=_client_call)
        sess = SimpleNamespace(target=self.target, _lock=threading.RLock(), client=client, state_directory=None, environ={})
        rendered = []

        def _fake_render(_sess, spec):
            rendered.append(spec["output"])
            return {"code": "ok", "result": {"ok": True, "relative_path": spec["output"], "job_id": f"j{len(rendered)}"}}

        with mock.patch("angelo_agent.headless_worker_helpers.run_post_render_for_session", side_effect=_fake_render):
            shots, was_list = headless_zero_lifecycle.normalize_post_renders([
                {"output": "a.png", "camera": "$cam_a"},
                {"output": "b.png", "camera": "$cam_b"},
            ])
            res = headless_zero_lifecycle.run_post_render_batch(sess, {"status": "committed"}, shots, was_list=was_list)
        self.assertTrue(res["post"]["ok"])
        self.assertEqual(rendered, ["a.png", "b.png"])
        # Switched to cam_a, cam_b, and restored orig_cam — ALL with defer_save=True!
        self.assertEqual(switched_cams, [(cam_a, True), (cam_b, True), (orig_cam, True)])
        self.assertEqual(len(res["post"]["render"]), 2)


class ScopedAliasRebindingTests(unittest.TestCase):
    def test_cross_program_rebind_shadows_cleanly_while_intra_program_duplicate_fails(self):
        prior_d1 = "scn:" + "a" * 32 + ":101"
        prior_floor = "scn:" + "a" * 32 + ":50"
        session_aliases = {"$d1": prior_d1, "$floor": prior_floor}
        table = identifiers.IdentifierTable("worker")

        # 1. Cross-program rebind: pre-rebind refs + self-referencing source resolve to prior object;
        #    post-rebind refs stay "$d1" (referring to the newly created object).
        ops = [
            {"kind": "transform", "target": "$d1", "parameters": {"location": [1, 0, 0]}},
            {"kind": "object_duplicate", "target": None, "parameters": {"source": "$d1", "alias": "d1"}},
            {"kind": "transform", "target": "$d1", "parameters": {"location": [5, 0, 0]}},
            {"kind": "transform", "target": "$floor", "parameters": {"location": [0, 0, 0]}},
        ]
        new_ops, final_lookup, created = headless_zero_lifecycle.resolve_scoped_session_aliases(
            ops, session_aliases, table, environ={"ANGELO_P1_ZERO_LIFECYCLE": "1"},
        )
        self.assertEqual(new_ops[0]["target"], prior_d1)
        self.assertEqual(new_ops[1]["parameters"]["source"], prior_d1)
        self.assertEqual(new_ops[1]["parameters"]["alias"], "d1")
        self.assertEqual(new_ops[2]["target"], "$d1")
        self.assertEqual(new_ops[3]["target"], prior_floor)
        self.assertIn("$d1", created)
        self.assertEqual(final_lookup["$floor"], prior_floor)

        # 2. Intra-program duplicate declaration STILL raises AliasCollisionError!
        dup_ops = [
            {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "a"}},
            {"kind": "transform", "target": "$a", "parameters": {"location": [1, 0, 0]}},
            {"kind": "create_primitive", "target": None, "parameters": {"primitive": "SPHERE", "alias": "a"}},
        ]
        with self.assertRaises(headless_session_batch.AliasCollisionError):
            headless_zero_lifecycle.resolve_scoped_session_aliases(
                dup_ops, {}, table, environ={"ANGELO_P1_ZERO_LIFECYCLE": "1"},
            )

        # 3. Deleting $a in between allows redeclaring $a in the same program.
        del_ops = [
            {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "a"}},
            {"kind": "object_delete", "target": "$a", "parameters": {}},
            {"kind": "create_primitive", "target": None, "parameters": {"primitive": "SPHERE", "alias": "a"}},
        ]
        out_del, _, _ = headless_zero_lifecycle.resolve_scoped_session_aliases(
            del_ops, {}, table, environ={"ANGELO_P1_ZERO_LIFECYCLE": "1"},
        )
        self.assertEqual(len(out_del), 3)

        # 4. With ANGELO_P1_ZERO_LIFECYCLE=0, legacy strict cross-program refusal holds!
        with self.assertRaises(headless_session_batch.AliasCollisionError):
            headless_zero_lifecycle.resolve_scoped_session_aliases(
                ops, session_aliases, table, environ={"ANGELO_P1_ZERO_LIFECYCLE": "0"},
            )

        # 5. Batch validator matches scoped vs strict semantics.
        batch_progs = [
            {"operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "p0"}}]},
            {"operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "p0"}}]},
        ]
        self.assertIsNone(headless_zero_lifecycle.validate_scoped_batch_aliases(
            batch_progs, {"$p0": prior_d1}, environ={"ANGELO_P1_ZERO_LIFECYCLE": "1"},
        ))
        self.assertIsNotNone(headless_zero_lifecycle.validate_scoped_batch_aliases(
            batch_progs, {"$p0": prior_d1}, environ={"ANGELO_P1_ZERO_LIFECYCLE": "0"},
        ))


class FastCoercionTests(unittest.TestCase):
    def test_numeric_array_fast_path_skips_recursion_and_preserves_string_coercion(self):
        verts = [[float(i), float(i % 7), 0.0] for i in range(5000)]
        faces = [[i, i + 1, i + 2] for i in range(0, 4995, 3)]
        prog = {
            "mode": "APPLY",
            "operations": [{
                "kind": "mesh_from_data", "target": None,
                "parameters": {
                    "name": "BigMesh", "verts": verts, "faces": faces,
                    "location": '["1", "2.5", "0"]', "merge_distance": "0.001",
                },
            }],
        }
        calls = [0]
        orig = schema_dialects._coerce_value

        def _counting(*a, **kw):
            calls[0] += 1
            return orig(*a, **kw)

        with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "1"}):
            with mock.patch.object(schema_dialects, "_coerce_value", side_effect=_counting):
                coerced, _w = schema_dialects.coerce_direct_arguments("angelo_scene_program", prog, tool_specs.TOOL_MAP)
        # Sibling stringified fields STILL coerced, while 5,000 verts + 1,665 faces skipped recursion (< 25 calls)!
        p = coerced["operations"][0]["parameters"]
        self.assertEqual(p["location"], [1, 2.5, 0])
        self.assertEqual(p["merge_distance"], 0.001)
        self.assertIs(p["verts"], verts)
        self.assertLess(calls[0], 25)

        # Stringified elements inside verts/edges STILL get coerced cleanly!
        mixed = {
            "mode": "APPLY",
            "operations": [{"kind": "mesh_from_data", "target": None, "parameters": {
                "verts": [[0, 0, 0], ["1", "2", "3"], [0, 1, 0]],
                "edges": [["0", "1"]],
            }}],
        }
        with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "1"}):
            c_mix, _ = schema_dialects.coerce_direct_arguments("angelo_scene_program", mixed, tool_specs.TOOL_MAP)
        self.assertEqual(c_mix["operations"][0]["parameters"]["verts"], [[0, 0, 0], [1, 2, 3], [0, 1, 0]])
        self.assertEqual(c_mix["operations"][0]["parameters"]["edges"], [[0, 1]])

        # Explicit already_coerced=True and skip_double_coercion context eliminate second pass!
        calls[0] = 0
        with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "1"}):
            with mock.patch.object(schema_dialects, "_coerce_value", side_effect=_counting):
                same, w2 = schema_dialects.coerce_direct_arguments(
                    "angelo_scene_program", coerced, tool_specs.TOOL_MAP, already_coerced=True,
                )
                self.assertIs(same, coerced)
                self.assertEqual(w2, [])
                self.assertEqual(calls[0], 0)
                with schema_dialects.skip_double_coercion("angelo_scene_program", coerced):
                    same2, w3 = schema_dialects.coerce_direct_arguments("angelo_scene_program", coerced, tool_specs.TOOL_MAP)
                    self.assertIs(same2, coerced)
                    self.assertEqual(w3, [])
                    self.assertEqual(calls[0], 0)
                    # Different tool inside scope is NOT bypassed!
                    q_out, _ = schema_dialects.coerce_direct_arguments(
                        "angelo_query", {"queries": [{"kind": "SUMMARY", "limit": "5"}]}, tool_specs.TOOL_MAP,
                    )
                    self.assertEqual(q_out["queries"][0]["limit"], 5)

        # With ANGELO_P1_ZERO_LIFECYCLE=0, already_coerced does not bypass (clean ablation).
        with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "0"}):
            q_out2, _ = schema_dialects.coerce_direct_arguments(
                "angelo_query", {"queries": [{"kind": "SUMMARY", "limit": "7"}]}, tool_specs.TOOL_MAP, already_coerced=True,
            )
            self.assertEqual(q_out2["queries"][0]["limit"], 7)


class _MockTree:
    def __init__(self, nodes=()):
        self.nodes = list(nodes)
        self.animation_data = None


class _MockMat(dict):
    _uid_seq = 500
    __hash__ = object.__hash__
    __eq__ = object.__eq__

    def __init__(self, name, *, uid=None, library=None, override_library=None, animation_data=None, node_tree=None):
        super().__init__()
        self.name = name
        _MockMat._uid_seq += 1
        self.session_uid = uid if uid is not None else _MockMat._uid_seq
        self.library = library
        self.override_library = override_library
        self.animation_data = animation_data
        self.node_tree = node_tree
        self.is_embedded_data = False

    def copy(self):
        tree_copy = (
            _MockTree([SimpleNamespace(node_tree=n.node_tree) for n in self.node_tree.nodes])
            if self.node_tree is not None else None
        )
        return _MockMat(self.name + ".001", node_tree=tree_copy)


class _MockMatCollection(dict):
    def get(self, name, default=None):
        return super().get(name, default)


class _MockContext:
    def __init__(self, *, allow_scene=False):
        self.objects = {}
        self.aliases = {}
        self.extras = {}
        self.owned_ids = set()
        self.created_ids = []
        self.allow_scene_material_lookup = allow_scene

    def track_id(self, block):
        self.owned_ids.add(block)
        self.created_ids.append(block)
        return block

    def resolve(self, ref):
        return self.objects[ref]


class SceneWideMaterialAssignTests(unittest.TestCase):
    def _load_action_materials(self, mats, *, background=False):
        fake_bpy = SimpleNamespace(
            data=SimpleNamespace(materials=mats),
            app=SimpleNamespace(background=background),
            types=SimpleNamespace(Material=_MockMat),
        )
        mesh_helpers = SimpleNamespace(_mesh=None, _face_selection=None, _readback=None)
        return mock.patch.dict(sys.modules, {"bpy": fake_bpy, "angelo_agent.action_context": mesh_helpers})

    def test_scene_material_fallback_clones_cleanly_and_respects_gates(self):
        grp = _MockMat("DetailGroup", uid=900)
        tree = _MockTree([SimpleNamespace(node_tree=grp)])
        live = _MockMat("Oak_Bark", uid=77, node_tree=tree)
        lib_mat = _MockMat("Linked_Mat", uid=78, library=object())
        priv_mat = _MockMat("__angelo_temp_1", uid=79)
        anim_mat = _MockMat("Anim_Mat", uid=80, animation_data=SimpleNamespace(action=object(), drivers=[], nla_tracks=[]))
        mats = _MockMatCollection({m.name: m for m in (live, lib_mat, priv_mat, anim_mat)})
        target_obj = SimpleNamespace(material_slots=[])

        with self._load_action_materials(mats, background=True):
            sys.modules.pop("angelo_agent.action_materials", None)
            am = importlib.import_module("angelo_agent.action_materials")
            try:
                ctx = _MockContext(allow_scene=False)
                # 1. Background + flag ON -> finds live Oak_Bark via private staged clone (never mutates live!).
                with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "1"}):
                    cloned = am._find(ctx, target_obj, {"material": "Oak_Bark", "source": None}, "$new")
                    mats[cloned.name] = cloned
                    self.assertIsNot(cloned, live)
                    self.assertIn(cloned, ctx.owned_ids)
                    self.assertEqual(cloned[node_edit_spec.SOURCE], 77)
                    self.assertNotIn(node_edit_spec.SOURCE, live.keys())
                    # Nested node group cloned and tagged with SOURCE too!
                    self.assertIsNot(cloned.node_tree.nodes[0].node_tree, grp)
                    self.assertEqual(cloned.node_tree.nodes[0].node_tree[node_edit_spec.SOURCE], 900)
                    # Second lookup reuses the same staged clone!
                    cloned2 = am._find(ctx, target_obj, {"material": "Oak_Bark", "source": None}, "$new2")
                    self.assertIs(cloned2, cloned)

                    # Library-linked, private __angelo_, and animated materials are safely refused!
                    for forbidden in ("Linked_Mat", "__angelo_temp_1", "Anim_Mat", "NonExistent"):
                        with self.assertRaisesRegex(ValueError, "MATERIAL_NOT_FOUND"):
                            am._find(ctx, target_obj, {"material": forbidden, "source": None}, "$new")

                # 2. Flag OFF -> strictly refuses even in background mode!
                ctx_off = _MockContext(allow_scene=True)
                with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "0"}):
                    with self.assertRaisesRegex(ValueError, "MATERIAL_NOT_FOUND"):
                        am._find(ctx_off, target_obj, {"material": "Oak_Bark", "source": None}, "$new")
            finally:
                sys.modules.pop("angelo_agent.action_materials", None)

        # 3. Non-background desktop GUI without allow_scene_material_lookup -> refuses strictly!
        with self._load_action_materials(mats, background=False):
            sys.modules.pop("angelo_agent.action_materials", None)
            am = importlib.import_module("angelo_agent.action_materials")
            try:
                ctx_gui = _MockContext(allow_scene=False)
                with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "1"}):
                    with self.assertRaisesRegex(ValueError, "MATERIAL_NOT_FOUND"):
                        am._find(ctx_gui, target_obj, {"material": "Oak_Bark", "source": None}, "$new")
                    # Explicit opt-in allow_scene_material_lookup=True enables it cleanly.
                    ctx_opt = _MockContext(allow_scene=True)
                    found = am._find(ctx_opt, target_obj, {"material": "Oak_Bark", "source": None}, "$new")
                    self.assertIn(found, ctx_opt.owned_ids)
                    self.assertEqual(found[node_edit_spec.SOURCE], 77)
            finally:
                sys.modules.pop("angelo_agent.action_materials", None)


class WorkerPerfEnvForwardingTests(unittest.TestCase):
    def test_worker_environment_forwards_validated_perf_flags_and_trace_log(self):
        from angelo_agent import perf_flags, server_pool_worker, worker_process
        env = {
            "PATH": "/bin", "HOME": "/h",
            "ANGELO_P1_APVM": "0",
            "ANGELO_P1_TREEGEN_TIERS": "0",
            "ANGELO_P1_CPP_TEXTURED_GLB": "0",
            "ANGELO_P1_CACHED_DIGEST": "1",
            "ANGELO_P2_CYCLES_PREWARM": "0",
            "ANGELO_P2_TREEGEN_INSTANCING": "1",
            "ANGELO_TRACE_TELEMETRY": "1",
            "ANGELO_TRACE_LOG": "/tmp/ablation_trace.jsonl",
        }
        for plat in ("darwin", "linux", "win32"):
            kept = worker_process.worker_environment(env, "/p", platform=plat)
            for k, v in env.items():
                if k.startswith("ANGELO_"):
                    self.assertEqual(kept.get(k), v, f"{plat}:{k}")
        with tempfile.TemporaryDirectory() as tmp:
            sp_env = server_pool_worker.worker_environment(env, tmp, platform="linux")
            self.assertEqual(sp_env.get("ANGELO_P1_TREEGEN_TIERS"), "0")
            self.assertEqual(sp_env.get("ANGELO_TRACE_LOG"), "/tmp/ablation_trace.jsonl")

        # Invalid values or non-.jsonl / injected paths are dropped cleanly.
        bad = worker_process.worker_environment({
            "PATH": "/bin", "HOME": "/h",
            "ANGELO_P1_APVM": "evil",
            "ANGELO_TRACE_LOG": "/tmp/bad.txt\nrm -rf /",
        }, "/p", platform="linux")
        self.assertNotIn("ANGELO_P1_APVM", bad)
        self.assertNotIn("ANGELO_TRACE_LOG", bad)

    def test_all_nine_v400_pillars_locked_on_by_default(self):
        """Regression lock: all 9 proven Phase 1 & Phase 2 v4.0.0 winners stay ON by default."""
        from angelo_agent import perf_flags
        required_winners = (
            "ANGELO_P1_APVM",
            "ANGELO_P1_ZERO_LIFECYCLE",
            "ANGELO_P1_DEFER_SAVE",
            "ANGELO_P1_TREEGEN_TIERS",
            "ANGELO_P1_CPP_TEXTURED_GLB",
            "ANGELO_P1_CACHED_DIGEST",
            "ANGELO_P2_CPP_CAD_BRIDGE",
            "ANGELO_P2_CYCLES_PREWARM",
            "ANGELO_P2_TREEGEN_INSTANCING",
        )
        snap = perf_flags.snapshot(environ={})
        for flag in required_winners:
            self.assertIn(flag, perf_flags.FLAG_SPECS)
            self.assertEqual(perf_flags.FLAG_SPECS[flag][0], "1", f"{flag} default must stay locked ON ('1')")
            self.assertTrue(snap.get(flag), f"{flag} must evaluate True under empty environ")
        for fn in (
            perf_flags.p1_apvm,
            perf_flags.p1_zero_lifecycle,
            perf_flags.p1_defer_save,
            perf_flags.p1_treegen_tiers,
            perf_flags.p1_cpp_textured_glb,
            perf_flags.p1_cached_digest,
            perf_flags.p2_cpp_cad_bridge,
            perf_flags.p2_cycles_prewarm,
            perf_flags.p2_treegen_instancing,
        ):
            self.assertTrue(fn(environ={}), f"{fn.__name__}() must default True")

    def test_all_fifteen_v400_mars_shots_locked_on_by_default(self):
        """Regression lock: all 15 empirically proven Mars-Shot flags stay ON by default in v4.0.0."""
        from angelo_agent import perf_flags
        mars_winners = (
            ("ANGELO_MARS_CHRONOS", perf_flags.mars_chronos),
            ("ANGELO_MARS_MYCELIUM", perf_flags.mars_mycelium),
            ("ANGELO_MARS_HYDRA", perf_flags.mars_hydra),
            ("ANGELO_MARS_RT_ORACLE", perf_flags.mars_rt_oracle),
            ("ANGELO_MARS_ZERO_COPY", perf_flags.mars_zero_copy),
            ("ANGELO_MARS_AETHER_PREVIEW", perf_flags.mars_aether_preview),
            ("ANGELO_MARS_FORGE_JIT", perf_flags.mars_forge_jit),
            ("ANGELO_MARS_HYBRID_SOLID", perf_flags.mars_hybrid_solid),
            ("ANGELO_MARS_SILVA_GPU", perf_flags.mars_silva_gpu),
            ("ANGELO_MARS_DIFF_LOOKDEV", perf_flags.mars_diff_lookdev),
            ("ANGELO_MARS_AUTO_SETTLE", perf_flags.mars_auto_settle),
            ("ANGELO_MARS_SPECULATIVE_3D", perf_flags.mars_speculative_3d),
            ("ANGELO_MARS_VAULT", perf_flags.mars_vault),
            ("ANGELO_MARS_INVERSE_APVM", perf_flags.mars_inverse_apvm),
            ("ANGELO_MARS_BIFROST", perf_flags.mars_bifrost),
        )
        snap = perf_flags.snapshot(environ={})
        for flag, fn in mars_winners:
            self.assertIn(flag, perf_flags.FLAG_SPECS)
            self.assertEqual(perf_flags.FLAG_SPECS[flag][0], "1", f"{flag} default must stay locked ON ('1')")
            self.assertTrue(snap.get(flag), f"{flag} must evaluate True under empty environ")
            self.assertTrue(fn(environ={}), f"{fn.__name__}() must default True")
            self.assertFalse(fn(environ={flag: "0"}), f"{fn.__name__}() must cleanly disable on {flag}=0")


if __name__ == "__main__":
    unittest.main()
