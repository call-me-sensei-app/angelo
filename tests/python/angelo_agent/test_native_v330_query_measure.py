# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for v3.3.0 angelo_query, angelo_measure, handles_v2 & fallback_telemetry."""

import suite_isolation  # noqa: F401

import ast, json, subprocess, sys, unittest  # noqa: E401
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ADDON_PARENT = Path(__file__).resolve().parents[3] / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    fallback_telemetry, handles_v2, identifiers, measure_tool_ops, measure_tool_spec,
    query_observations, query_tool_ops, query_tool_spec, refusal_codes, request_fences,
    schema_dialects, studio_agent,
)

EPOCH = "a" * 32
H1, H2, H3, H_SCENE = f"scn:{EPOCH}:1", f"scn:{EPOCH}:2", f"scn:{EPOCH}:3", f"scn:{EPOCH}:999"
REV1, REV2, REV_SCENE = "1" * 64, "2" * 64, "9" * 64
TOKEN = f"obs:{EPOCH}:{'b' * 32}"


def _eye4(tx=0.0, ty=0.0, tz=0.0, sx=1.0, sy=1.0, sz=1.0):
    return [[sx, 0.0, 0.0, tx], [0.0, sy, 0.0, ty], [0.0, 0.0, sz, tz], [0.0, 0.0, 0.0, 1.0]]


def _fake_mesh(verts, polys, edges=None):
    if edges is None:
        edges = sorted({(p[i], p[(i + 1) % len(p)]) if p[i] <= p[(i + 1) % len(p)] else (p[(i + 1) % len(p)], p[i])
                        for p in polys for i in range(len(p))})
    return SimpleNamespace(vertices=[SimpleNamespace(co=v) for v in verts],
                           polygons=[SimpleNamespace(vertices=p) for p in polys],
                           edges=[SimpleNamespace(vertices=e) for e in edges])


def _box_mesh(x0, x1, y0, y1, z0, z1, *, drop_top=False, extra_loose_vert=False, nonmanifold_fin=False, flip_top=False):
    verts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
             (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    polys = [(0, 3, 2, 1), (4, 7, 6, 5) if flip_top else (4, 5, 6, 7),
             (0, 1, 5, 4), (2, 3, 7, 6), (0, 4, 7, 3), (1, 2, 6, 5)]
    if drop_top: polys.pop(1)
    if nonmanifold_fin: verts.append((x1 + 1.0, y0, z0)); polys.append((1, 5, 8))
    if extra_loose_vert: verts.append((x1 + 5.0, y1 + 5.0, z1 + 5.0))
    return _fake_mesh(verts, polys)


def _l_shape_mesh():
    b1, b2 = _box_mesh(0.0, 3.0, 0.0, 1.0, 0.0, 1.0), _box_mesh(0.0, 1.0, 1.0, 3.0, 0.0, 1.0)
    off = len(b1.vertices)
    return _fake_mesh([v.co for v in b1.vertices] + [v.co for v in b2.vertices],
                      [p.vertices for p in b1.polygons] + [tuple(i + off for i in p.vertices) for p in b2.polygons])


def _fake_obj(name, uid, mesh=None, *, obj_type="MESH", matrix=None, props=None, parent=None, eval_mesh=None, bound_box=None):
    props, cleared = dict(props or {}), []
    class _Obj:
        def __init__(self):
            self.name, self.session_uid, self.type, self.data = name, uid, obj_type, mesh
            self.matrix_world = matrix if matrix is not None else _eye4()
            self.parent, self.mode, self.bound_box, self._cleared = parent, "OBJECT", bound_box, cleared
        def get(self, key, default=None): return props.get(key, default)
        def evaluated_get(self, _depsgraph):
            return SimpleNamespace(matrix_world=self.matrix_world, to_mesh=lambda: (self.data if eval_mesh is None else eval_mesh),
                                   to_mesh_clear=lambda: cleared.append(True))
    return _Obj()


def _fake_scene_queries(obj_map, rev_map=None, *, exec_fn=None):
    mod = ModuleType("angelo_agent.scene_queries")
    mod.MAX_OBJECTS, mod.SceneQueryError = 20000, type("SceneQueryError", (RuntimeError,), {})
    mod._main_thread, mod.document_epoch = (lambda: None), (lambda: EPOCH)
    mod.object_handle = lambda o: f"scn:{EPOCH}:{o.session_uid}"
    mod.resolve_object = lambda _w, h: obj_map[h]
    mod.object_revision = lambda _w, o: (rev_map or {})[o.session_uid]
    mod.execute = exec_fn or (lambda *_a, **_k: {})
    return mod


class StructuralHygieneTests(unittest.TestCase):
    def test_spdx_line_limits_no_star_imports_and_no_numpy_ok(self):
        addon = ADDON_PARENT / "angelo_agent"
        pure_mods = ("query_tool_spec", "measure_tool_spec", "handles_v2", "fallback_telemetry")
        for path in [addon / f"{m}.py" for m in pure_mods + ("query_tool_ops", "measure_tool_ops")] + [Path(__file__)]:
            src = path.read_text(encoding="utf-8")
            self.assertLessEqual(len(src.splitlines()), 450, f"{path.name} has {len(src.splitlines())} lines (> 450)")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", src[:200], path.name)
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", src[:200], path.name)
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"star import in {path.name}")
                if path.stem in pure_mods:
                    if isinstance(node, ast.Import):
                        self.assertFalse({a.name.split(".")[0] for a in node.names} & {"bpy", "bmesh", "mathutils", "numpy"}, path.name)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        self.assertNotIn(node.module.split(".")[0], {"bpy", "bmesh", "mathutils", "numpy"}, path.name)
        code = ("import sys; sys.modules.update({'numpy': None, 'bpy': None, 'bmesh': None, 'mathutils': None});"
                f"sys.path.insert(0, {str(ADDON_PARENT)!r});"
                "from angelo_agent import query_tool_spec, measure_tool_spec, handles_v2, fallback_telemetry;"
                "assert query_tool_spec.QUERY_NAMES == {'angelo_query'} and measure_tool_spec.MEASURE_NAMES == {'angelo_measure'};"
                "print('NO_NUMPY_OK')")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_tool_annotations_and_gemini_schema_safety(self):
        for tools in (query_tool_spec.QUERY_TOOLS, measure_tool_spec.MEASURE_TOOLS):
            tool = tools[0]
            self.assertEqual((len(tools), tool["annotations"]), (1, {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}))
            self.assertEqual(schema_dialects.gemini_safe_schema(tool["inputSchema"])["type"], "object")
            self.assertLess(len(json.dumps(tool, separators=(",", ":"))), 5000)


class HandlesV2Tests(unittest.TestCase):
    def test_round_payload_sig_figs_nonfinite_and_float_scalars(self):
        class float32:
            def __init__(self, v): self._v = v
            def __float__(self): return float(self._v)
        sample = {"handle": H1, "revision": REV1, "count": 1234567, "flag": True,
                  "pos": [0.30000001192092896, -0.0, 1.9999998807907104], "noise": 1.2246467991473532e-16,
                  "pair": (0.12345678, 0.0004123456), "bad": [float("inf"), float("-inf"), float("nan")],
                  "scalar": float32(0.30000001192092896), "scalar_nan": float32("nan")}
        r = handles_v2.round_payload(sample, sig_figs=4)
        self.assertEqual((r["handle"], r["revision"], r["count"], type(r["count"]), r["flag"]), (H1, REV1, 1234567, int, True))
        self.assertEqual((r["pos"], str(r["pos"][1]), r["noise"], r["pair"]), ([0.3, 0.0, 2.0], "0.0", 0.0, (0.1235, 0.0004123)))
        self.assertEqual((r["bad"], r["scalar"], type(r["scalar"]), r["scalar_nan"]), ([None, None, None], 0.3, float, None))
        json.dumps(r, allow_nan=False)
        full = handles_v2.round_payload(sample, sig_figs="FULL")
        self.assertEqual((full["pos"][0], full["bad"]), (0.30000001192092896, [None, None, None]))
        try:
            import numpy as np
            nr = handles_v2.round_payload({"a": np.float32(0.3), "b": np.float64(0.123456), "c": np.float32("nan")})
            self.assertEqual((nr, type(nr["a"])), ({"a": 0.3, "b": 0.1235, "c": None}, float))
        except ImportError: pass

    def test_extract_if_revision_bindings_and_self_healing_error(self):
        table = identifiers.IdentifierTable("sess-1")
        sh, sr = table.short_handle(H1), table.short_revision(H1, REV1)
        ops = [{"kind": "transform", "target": sh, "parameters": {"location": [1, 0, 0]}, "if_revision": sr},
               {"kind": "transform", "target": sh, "parameters": {"scale": [2, 2, 2]}, "if_revision": sr},
               {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}]
        cleaned, bindings = handles_v2.extract_if_revision_bindings(ops, table)
        self.assertEqual(bindings, [{"handle": H1, "revision": REV1}])
        self.assertTrue(all("if_revision" not in op for op in cleaned) and "if_revision" in ops[0])
        with self.assertRaises(identifiers.IdentifierError):
            handles_v2.extract_if_revision_bindings([{"kind": "transform", "target": "Cube", "if_revision": REV1}], table)
        for bad_ops in ([{"kind": "transform", "target": "$c1", "if_revision": REV1}],
                        [{"kind": "transform", "target": H1, "if_revision": REV1}, {"kind": "transform", "target": H1, "if_revision": REV2}]):
            with self.assertRaises(ValueError): handles_v2.extract_if_revision_bindings(bad_ops, table)
        self.assertEqual(handles_v2.apply_if_revision_bindings({"mode": "APPLY", "operations": ops}, table)["write_set"],
                         [{"handle": H1, "revision": REV1}])
        rows = [{"name": f"Obj_{i}", "type": "MESH", "handle": f"scn:{EPOCH}:{i + 1}", "bounds": [[0, 0, 0], [1, 1, 1]],
                 "object_revision": f"{i:064x}"} for i in range(150)]
        ca, obs = handles_v2.compact_script_after_observations({"scene_settings": {"handle": H_SCENE, "revision": REV_SCENE}, "objects": rows}, 24, 128)
        self.assertEqual((len(ca["objects"]), len(ca["compact_revisions"]), ca["omitted"], len(obs["objects"])), (24, 104, 22, 128))
        t2 = identifiers.IdentifierTable("sess-2"); comp = t2.compact(ca); t2.observe(obs)
        self.assertIn(t2.short_handle(f"scn:{EPOCH}:25"), comp["compact_revisions"])
        self.assertEqual(t2.bound_revision(f"scn:{EPOCH}:128"), f"{127:064x}")
        stale = handles_v2.build_self_healing_error("STALE_REVISION", "Changed", op_index=2, kind="transform", path=H1, got=REV1, current_revision=REV2)
        self.assertEqual((stale["stale_revision_diff"], stale["retry_with"]["tool"]), ({"submitted": REV1, "current": REV2}, "angelo_query"))
        self.assertEqual(handles_v2.build_self_healing_error("INVALID_ENUM", "Bad", kind="transform", got="WRDL", expected=["WORLD", "LOCAL"])["nearest"], ["WORLD"])


class QueryToolTests(unittest.TestCase):
    def test_validate_query_bounds_and_all_kinds(self):
        batch = query_tool_spec.validate_query("angelo_query", {"precision": 5, "queries": [
            {"id": "q1", "kind": "SUMMARY", "limit": 10}, {"id": "q2", "kind": "SEARCH", "pattern": "Cube", "object_type": "MESH"},
            {"id": "q3", "kind": "OBJECT", "target": H1, "fields": ["TRANSFORM", "MESH"]},
            {"id": "q4", "kind": "RELATIONSHIPS", "target": H1, "direction": "USES"},
            {"id": "q5", "kind": "DELTA", "observation_token": TOKEN}, {"id": "q6", "kind": "SETTINGS"},
            {"id": "q7", "kind": "DATA_PATH", "path": "scene.cycles", "depth": 2}, {"id": "q8", "kind": "BLEND_FILE", "list": "UNUSED"},
            {"id": "q9", "kind": "VERIFY", "checks": [{"kind": "object_type", "target": H1, "expected": "MESH"}]},
            {"id": "q10", "kind": "ASSEMBLY", "assembly_id": "chair_01"},
        ]})
        self.assertEqual((batch["precision"], len(batch["queries"])), (5, 10))
        self.assertEqual(query_tool_spec.validate_query("angelo_query", {"queries": [{"kind": "SETTINGS"}], "precision_mode": "FULL"})["precision"], "FULL")
        for bad in ({"queries": []}, {"queries": [{"kind": "SETTINGS"}] * 17}, {"queries": [{"kind": "SETTINGS"}], "precision": 1},
                    {"queries": [{"kind": "SETTINGS"}], "precision": "FULL", "precision_mode": "COMPACT"},
                    {"queries": [{"id": "a", "kind": "SETTINGS"}, {"id": "a", "kind": "SUMMARY"}]},
                    {"queries": [{"kind": "OBJECT", "target": "../Cube"}]}, {"queries": [{"kind": "OBJECT", "target": "scn:bad"}]},
                    {"queries": [{"kind": "OBJECT", "target": "$unresolved"}]}, {"queries": [{"kind": "DATA_PATH"}]},
                    {"queries": [{"kind": "SETTINGS", "target": H1}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError): query_tool_spec.validate_query("angelo_query", bad)

    def test_query_roundtrip_observations_verify_handles_pending_and_pagination(self):
        from angelo_agent import blend_file, data_read, scene_settings, scene_validation
        root_obj = _fake_obj("ChairRoot", 1, props={"_angelo_assembly_root": "chair_01"})
        leg_obj = _fake_obj("ChairLeg", 2, props={"_angelo_assembly_root": "chair_01", "_angelo_assembly_key": "leg_fl"}, parent=root_obj)
        window = SimpleNamespace(scene=SimpleNamespace(name="Scene", frame_current=12, objects=[root_obj, leg_obj]),
                                 view_layer=SimpleNamespace(objects=SimpleNamespace(active=root_obj, selected=[root_obj])))
        def fake_sq_exec(_win, name, args):
            if name == "angelo_scene_search":
                return {"objects": [{"object": H1, "name": "ChairRoot", "type": "MESH", "location": [0.30000001192092896, -0.0, 1.0],
                                     "object_revision": REV1, "revision_exact": True, "program_revision_supported": True, "revision_limitations": []}],
                        "truncated": False, "observation_token": TOKEN, "page": {"offset": 0, "limit": 50, "returned": 1, "total": 1}}
            if name == "angelo_scene_object":
                return {"object": args["object"], "name": "ChairRoot", "type": "MESH", "object_revision": REV1,
                        "revision_exact": True, "program_revision_supported": True, "revision_limitations": []}
            return {"object": args.get("object"), "relationships": [], "changes": []}

        import angelo_agent as _pkg
        fake_sq = _fake_scene_queries({H1: root_obj, H2: leg_obj}, {1: REV1, 2: REV2}, exec_fn=fake_sq_exec)
        with mock.patch.dict(sys.modules, {"angelo_agent.scene_queries": fake_sq}), \
             mock.patch.object(_pkg, "scene_queries", fake_sq, create=True), \
             mock.patch.object(scene_settings, "scene_handle", return_value=H_SCENE), \
             mock.patch.object(scene_settings, "settings_revision", return_value=REV_SCENE), \
             mock.patch.object(scene_settings, "execute", return_value={"handle": H_SCENE, "revision": REV_SCENE, "name": "Scene", "values": {"render.engine": "CYCLES"}}), \
             mock.patch.object(data_read, "execute", return_value={"found": True, "kind": "PROPERTY", "property": {"value": 0.30000001192092896}}), \
             mock.patch.object(blend_file, "execute", return_value={"readable": True, "datablocks": [{"type": "meshes", "count": 2}]}), \
             mock.patch.object(scene_validation, "execute", return_value={"passed": True, "status": "pass", "checks": []}):
            res = query_tool_ops.execute(window, {"queries": [
                {"id": "sum", "kind": "SUMMARY"}, {"id": "obj", "kind": "OBJECT", "target": H1}, {"id": "set", "kind": "SETTINGS"},
                {"id": "dp", "kind": "DATA_PATH", "path": "scene.cycles.samples"}, {"id": "bf", "kind": "BLEND_FILE"},
                {"id": "ver", "kind": "VERIFY", "checks": [{"kind": "object_type", "target": H1, "expected": "MESH"}]},
                {"id": "asm", "kind": "ASSEMBLY", "assembly_id": "chair_01"},
            ]})

        self.assertTrue(res["ok"] and res["read_only"] and not res["scene_changed"])
        by_id = {r["id"]: r["data"] for r in res["results"]}
        self.assertEqual((by_id["dp"]["property"]["value"], by_id["sum"]["objects"][0]["location"]), (0.3, [0.3, 0.0, 1.0]))
        self.assertEqual((by_id["asm"]["assembly_count"], by_id["asm"]["assemblies"][0]["member_count"]), (1, 2))
        self.assertTrue(all(r.get("revision_exact") is True for r in res["observed_objects"]))
        self.assertEqual(res["observed_scene_settings"], {"handle": H_SCENE, "revision": REV_SCENE})

        # FULL ASTRA-02 + FABLE-09 roundtrip via BOTH prepare_observation (Codex) AND observe_lookups (Claude)
        table = identifiers.IdentifierTable("sess-q")
        fence = request_fences.RequestFence(1, 1)
        req_owner = request_fences.DeliveryOwner(fence)
        host = SimpleNamespace(_identifiers=table, _epoch=1, _request_generation=1, _closing=False)
        ctx = SimpleNamespace(host=host, short_identifiers=True, cancelled=False, request_fence=fence,
                              delivery_owner=req_owner, compact_identifiers=table.compact)
        table.compact(res)
        deliver = query_observations.prepare_observation(ctx, "angelo_query", res, table, request_fences.DeliveryOwner(fence, req_owner))
        self.assertIsNone(table.observed(H1)); deliver()
        self.assertEqual((table.observed(H1), table.observed(H2), table.observed(H_SCENE), table.scene_handle), (REV1, REV2, REV_SCENE, H_SCENE))
        s1, s2 = table.short_handle(H1), table.short_handle(H2)
        prog = identifiers.expand_call("angelo_scene_program", {"mode": "APPLY", "operations": [
            {"kind": "transform", "target": s1, "parameters": {"location": [1, 2, 3]}},
            {"kind": "property_set", "parameters": {"values": {"render.resolution_x": 1920}}},
        ]}, table)
        self.assertEqual(prog["write_set"], [{"handle": H1, "revision": REV1}, {"handle": H_SCENE, "revision": REV_SCENE}])

        # FABLE-09: listing-only omitted rows preserve prior bindings; genuine UNSUPPORTED limitations revoke
        query_observations.observe_lookups(ctx, [{"tool": "angelo_query"}], [{"ok": True, "observed_objects": [
            {"handle": H1, "revision_exact": False, "revision_omitted": {"reason": "SEARCH_BUDGET"}},
            {"handle": H2, "revision_exact": False, "revision_omitted": {"reason": "NOT_OFFERED"}}]}])
        self.assertEqual((table.observed(H1), table.observed(H2)), (REV1, REV2))
        query_observations.observe_lookups(ctx, [{"tool": "angelo_query"}], [{"ok": True, "observed_objects": [
            {"handle": H2, "revision_exact": False, "revision_limitations": ["edit_mode"],
             "revision_omitted": {"reason": "UNSUPPORTED", "detail": "edit_mode"}}]}])
        self.assertIsNone(table.observed(H2))

        # ASTRA-11: VERIFY short handles expand to string handles (never {"object": ...}) + validate_query passes
        ver_exp = identifiers.expand_call("angelo_query", {"queries": [{"kind": "VERIFY", "checks": [
            {"kind": "object_type", "target": s1, "expected": "MESH"}, {"kind": "parent", "target": s1, "expected": s2}]}]}, table)
        self.assertEqual((ver_exp["queries"][0]["checks"][0]["target"], ver_exp["queries"][0]["checks"][1]["expected"]), (H1, H2))
        query_tool_spec.validate_query("angelo_query", ver_exp)

        # ASTRA-11: external .blend StudioPending single vs multi-query batch
        cancelled = []
        mk_pending = lambda: studio_agent.StudioPending(lambda: None, lambda: cancelled.append(True))  # noqa: E731
        with mock.patch.dict(sys.modules, {"angelo_agent.scene_queries": fake_sq}), \
             mock.patch.object(_pkg, "scene_queries", fake_sq, create=True), \
             mock.patch.object(scene_settings, "execute", return_value={"handle": H_SCENE, "revision": REV_SCENE, "name": "Scene", "values": {}}), \
             mock.patch.object(blend_file, "execute", side_effect=lambda *_a: mk_pending()):
            self.assertIsInstance(query_tool_ops.execute(window, {"queries": [{"kind": "BLEND_FILE", "file": "ext.blend"}]}), studio_agent.StudioPending)
            multi = query_tool_ops.execute(window, {"queries": [{"kind": "SETTINGS"}, {"kind": "BLEND_FILE", "file": "ext.blend"}]})
            self.assertFalse(multi["ok"])
            self.assertTrue(multi["results"][1]["pending"] and multi["results"][1]["data"]["pending"] and len(cancelled) == 1)
            self.assertIn("angelo_blend_file", multi["results"][1]["data"]["note"])

        # FABLE-23: SEARCH & SUMMARY pagination past 100, filtered truncated, SUMMARY fields
        all_rows = [{"object": f"scn:{EPOCH}:{i + 1}", "name": f"M{i}", "type": "MESH", "object_revision": f"{i:064x}",
                     "revision_exact": True, "program_revision_supported": True, "revision_limitations": []} for i in range(150)]
        def paged_sq(_w, _n, a):
            off = int(a["cursor"].split(":")[1]) if "cursor" in a else 0
            chunk = all_rows[off:off + a["limit"]]
            nxt = f"page:{off + len(chunk)}" if off + len(chunk) < len(all_rows) else None
            return {"objects": chunk, "truncated": False, "next_cursor": nxt, "observation_token": TOKEN,
                    "page": {"offset": off, "limit": a["limit"], "returned": len(chunk), "total": len(all_rows)}}
        big_win = SimpleNamespace(scene=SimpleNamespace(name="Big", frame_current=1, objects=[_fake_obj(f"O{i}", i + 1) for i in range(200)]),
                                  view_layer=SimpleNamespace(objects=SimpleNamespace(active=None, selected=[])))
        fake_sq2 = _fake_scene_queries({}, exec_fn=paged_sq)
        with mock.patch.dict(sys.modules, {"angelo_agent.scene_queries": fake_sq2}), \
             mock.patch.object(_pkg, "scene_queries", fake_sq2, create=True), \
             mock.patch.object(scene_settings, "scene_handle", return_value=H_SCENE), \
             mock.patch.object(scene_settings, "settings_revision", return_value=REV_SCENE):
            pr = query_tool_ops.execute(big_win, {"queries": [
                {"id": "s1", "kind": "SEARCH", "offset": 120, "limit": 20}, {"id": "s2", "kind": "SEARCH", "offset": 120, "limit": 30},
                {"id": "sum_p", "kind": "SUMMARY", "offset": 120, "limit": 30},
                {"id": "sum_f", "kind": "SUMMARY", "fields": ["scene", "object_count", "type_counts"]},
            ]})
        pb = {r["id"]: r["data"] for r in pr["results"]}
        self.assertEqual((len(pb["s1"]["objects"]), pb["s1"]["objects"][0]["name"], pb["s1"]["truncated"]), (20, "M120", True))
        self.assertEqual((len(pb["s2"]["objects"]), pb["s2"]["objects"][-1]["name"], pb["s2"]["truncated"]), (30, "M149", False))
        self.assertEqual((len(pb["sum_p"]["objects"]), pb["sum_p"]["objects"][0]["name"], pb["sum_p"]["truncated"]), (30, "M120", False))
        self.assertEqual(set(pb["sum_f"].keys()), {"scene", "object_count", "type_counts"})


class MeasureToolTests(unittest.TestCase):
    def test_validate_measure_rules_and_local_refusal(self):
        ok = measure_tool_spec.validate_measure("angelo_measure", {"measurements": [
            {"id": "b", "kind": "BOUNDS", "target": H1, "space": "LOCAL", "assert_op": "==", "assert_value": 1.0, "assert_tolerance": 0.01},
            {"id": "d", "kind": "DISTANCE", "target": H1, "origin": [0, 0, 0], "space": "LOCAL"},
            {"id": "g", "kind": "GAP_OVERLAP", "target": H1, "target_b": H2},
            {"id": "r", "kind": "RAY_CAST", "origin": [0, 0, 5], "direction": [0, 0, -1]},
        ]})
        self.assertEqual(ok["precision"], 4)
        for bad in ({"measurements": []}, {"measurements": [{"kind": "BOUNDS", "target": H1, "assert_op": "=="}]},
                    {"measurements": [{"kind": "GAP_OVERLAP", "target": H1, "target_b": H1}]},
                    {"measurements": [{"kind": "RAY_CAST", "origin": [0, 0, 0], "direction": [0, 0, 0]}]},
                    {"measurements": [{"kind": "VOLUME", "target": "../Cube"}]},
                    {"measurements": [{"kind": "VOLUME", "target": "scn:bad"}]},
                    {"measurements": [{"kind": "DISTANCE", "target": H1, "target_b": H2, "space": "LOCAL"}]},
                    {"measurements": [{"kind": "GAP_OVERLAP", "target": H1, "target_b": H2, "space": "LOCAL"}]},
                    {"measurements": [{"kind": "CLEARANCE", "target": H1, "target_b": H2, "space": "LOCAL"}]},
                    {"measurements": [{"kind": "CONTACT", "target": H1, "target_b": H2, "space": "LOCAL"}]},
                    {"measurements": [{"kind": "RAY_CAST", "origin": [0, 0, 5], "direction": [0, 0, -1], "space": "LOCAL"}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError): measure_tool_spec.validate_measure("angelo_measure", bad)

    def test_measure_geometry_bvh_honesty_assertions_and_fable_fixes(self):
        cube_base = _box_mesh(0.0, 1.0, 0.0, 1.0, 0.0, 1.0)
        cube_obj = _fake_obj("UnitCube", 1, cube_base, eval_mesh=_box_mesh(0.0, 2.0, 0.0, 2.0, 0.0, 2.0))
        l_obj, notch_cube = _fake_obj("LBracket", 2, _l_shape_mesh()), _fake_obj("NotchCube", 3, _box_mesh(1.5, 2.5, 1.5, 2.5, 0.0, 1.0))
        overlap_cube, open_box = _fake_obj("OverlapCube", 4, _box_mesh(0.5, 1.5, 0.5, 1.5, 0.0, 1.0)), _fake_obj("OpenBox", 5, _box_mesh(0.0, 1.0, 0.0, 1.0, 0.0, 1.0, drop_top=True, extra_loose_vert=True))
        nonman_box, mirror_cube = _fake_obj("NonMan", 6, _box_mesh(0.0, 1.0, 0.0, 1.0, 0.0, 1.0, nonmanifold_fin=True)), _fake_obj("Mirrored", 7, cube_base, matrix=_eye4(sx=-1.0))
        empty_a, empty_b = _fake_obj("EmptyA", 8, None, obj_type="EMPTY", bound_box=[(0, 0, 0), (2, 2, 2)]), _fake_obj("EmptyB", 9, None, obj_type="EMPTY", bound_box=[(1, 1, 1), (3, 3, 3)])
        float_cube, touch_cube = _fake_obj("FloatCube", 10, _box_mesh(0.0, 1.0, 0.0, 1.0, 0.30000001192092896, 1.300000011920929)), _fake_obj("TouchCube", 11, _box_mesh(1.0, 2.0, 0.0, 1.0, 0.0, 1.0))
        flipped_cube, degen_obj = _fake_obj("Flipped", 12, _box_mesh(0.0, 1.0, 0.0, 1.0, 0.0, 1.0, flip_top=True)), _fake_obj("Degen", 13, _fake_mesh([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0)], [(0, 1, 2)]))
        terrain, wide_box = _fake_obj("Terrain", 14, _fake_mesh([(-5, -5, 2), (5, -5, 2), (5, 5, 2), (-5, 5, 2)], [(0, 1, 2, 3)])), _fake_obj("Wide", 15, _box_mesh(0.0, 1234.5678, 0.0, 1.0, 0.0, 1.0))
        all_objs = [cube_obj, l_obj, notch_cube, overlap_cube, open_box, nonman_box, mirror_cube, empty_a, empty_b,
                    float_cube, touch_cube, flipped_cube, degen_obj, terrain, wide_box]
        h = lambda o: f"scn:{EPOCH}:{o.session_uid}"  # noqa: E731
        fake_sq = _fake_scene_queries({h(o): o for o in all_objs})
        window = SimpleNamespace(scene=SimpleNamespace(objects=all_objs), view_layer=SimpleNamespace(depsgraph=object()))
        # FABLE-19 direct degenerate _point_tri_dist_sq check (collinear + collapsed)
        self.assertAlmostEqual(measure_tool_ops._point_tri_dist_sq((1.0, 1.0, 0.0), (0, 0, 0), (1, 0, 0), (2, 0, 0)), 1.0)
        self.assertAlmostEqual(measure_tool_ops._point_tri_dist_sq((1.0, 0.0, 0.0), (0, 0, 0), (0, 0, 0), (0, 0, 0)), 1.0)
        import angelo_agent as _pkg
        with mock.patch.dict(sys.modules, {"angelo_agent.scene_queries": fake_sq}), \
             mock.patch.object(_pkg, "scene_queries", fake_sq, create=True):
            res = measure_tool_ops.execute(window, {"measurements": [
                {"id": "eval_dim", "kind": "DIMENSIONS", "target": h(cube_obj), "evaluated": True, "assert_op": "==", "assert_value": 2.0},
                {"id": "base_dim", "kind": "DIMENSIONS", "target": h(cube_obj), "evaluated": False, "assert_op": "==", "assert_value": 1.0},
                {"id": "l_notch", "kind": "GAP_OVERLAP", "target": h(l_obj), "target_b": h(notch_cube), "assert_op": ">=", "assert_value": 0.49},
                {"id": "true_ov", "kind": "CLEARANCE", "target": h(l_obj), "target_b": h(overlap_cube)},
                {"id": "bbox_only", "kind": "GAP_OVERLAP", "target": h(empty_a), "target_b": h(empty_b)},
                {"id": "ground_ok", "kind": "CONTACT", "target": h(l_obj), "ground_z": 0.0, "assert_op": "<=", "assert_value": 1e-4},
                {"id": "ground_flt", "kind": "CONTACT", "target": h(float_cube), "ground_z": 0.0},
                {"id": "ray_hit", "kind": "RAY_CAST", "target": h(notch_cube), "origin": [2.0, 2.0, 5.0], "direction": [0, 0, -1], "assert_op": "==", "assert_value": 4.0},
                {"id": "ray_mir", "kind": "RAY_CAST", "target": h(mirror_cube), "origin": [-0.5, 0.5, 5.0], "direction": [0, 0, -1]},
                {"id": "man_ok", "kind": "MANIFOLD", "target": h(notch_cube), "assert_op": "==", "assert_value": 0},
                {"id": "man_open", "kind": "MANIFOLD", "target": h(open_box)}, {"id": "man_nm", "kind": "MANIFOLD", "target": h(nonman_box)},
                {"id": "man_flip", "kind": "MANIFOLD", "target": h(flipped_cube)}, {"id": "vol_flip", "kind": "VOLUME", "target": h(flipped_cube)},
                {"id": "vol_mir", "kind": "VOLUME", "target": h(mirror_cube), "assert_op": "==", "assert_value": 1.0},
                {"id": "wide_eq", "kind": "DIMENSIONS", "target": h(wide_box), "assert_op": "==", "assert_value": 1235.0},
            ]})
            d_res = measure_tool_ops.execute(window, {"measurements": [
                {"id": "deg_d", "kind": "DISTANCE", "target": h(degen_obj), "origin": [1.0, 1.0, 0.0]},
                {"id": "deg_p", "kind": "GAP_OVERLAP", "target": h(degen_obj), "target_b": h(notch_cube)},
                {"id": "deg_r", "kind": "RAY_CAST", "target": h(degen_obj), "origin": [1.0, 0.0, 2.0], "direction": [0, 0, -1]},
                {"id": "wide_strict", "kind": "DIMENSIONS", "target": h(wide_box), "assert_op": "==", "assert_value": 1235.0, "assert_tolerance": 1e-4},
            ]})
            with mock.patch.object(measure_tool_ops, "_surface_area", side_effect=RuntimeError("boom")):
                iso_res = measure_tool_ops.execute(window, {"measurements": [
                    {"id": "bad", "kind": "AREA", "target": h(notch_cube)}, {"id": "good", "kind": "VOLUME", "target": h(notch_cube)}]})
            with mock.patch.dict(sys.modules, {"angelo_agent.action_spatial_clearance": SimpleNamespace(
                mesh_clearance_indexed=mock.Mock(side_effect=refusal_codes.RefusalError("budget", code="LIMIT_EXCEEDED")))}):
                ref_res = measure_tool_ops.execute(window, {"measurements": [
                    {"id": "ref", "kind": "GAP_OVERLAP", "target": h(cube_obj), "target_b": h(touch_cube), "evaluated": False},
                    {"id": "ok_sib", "kind": "AREA", "target": h(notch_cube)}]})
            with mock.patch.dict(sys.modules, {"angelo_agent.action_spatial_clearance": SimpleNamespace(
                mesh_clearance_indexed=mock.Mock(side_effect=ImportError("no numpy")))}):
                fb_res = measure_tool_ops.execute(window, {"measurements": [
                    {"id": "fb_touch", "kind": "GAP_OVERLAP", "target": h(cube_obj), "target_b": h(touch_cube), "evaluated": False},
                    {"id": "fb_pen", "kind": "GAP_OVERLAP", "target": h(cube_obj), "target_b": h(overlap_cube), "evaluated": False},
                    {"id": "fb_terr", "kind": "GAP_OVERLAP", "target": h(cube_obj), "target_b": h(terrain), "evaluated": False}]})

        self.assertTrue(res["ok"] and res["all_assertions_passed"] and bool(cube_obj._cleared))
        by_id = {r["id"]: r["data"] for r in res["results"]}
        self.assertEqual((by_id["eval_dim"]["dimensions"], by_id["base_dim"]["dimensions"]), ([2.0, 2.0, 2.0], [1.0, 1.0, 1.0]))
        self.assertEqual((by_id["l_notch"]["method"], by_id["l_notch"]["bbox_overlaps"], by_id["l_notch"]["confirmed_intersection"], by_id["l_notch"]["status"]),
                         ("MESH_BVH", True, False, "GAP"))
        self.assertEqual((by_id["true_ov"]["clearance_state"], by_id["bbox_only"]["status"]), ("INTERSECTING", "BBOX_OVERLAP_UNCONFIRMED"))
        self.assertEqual((by_id["ground_ok"]["in_contact"], by_id["ground_flt"]["status"], by_id["ground_flt"]["gap"]), (True, "FLOATING", 0.3))
        self.assertEqual((by_id["ray_hit"]["location"], by_id["ray_mir"]["normal"]), ([2.0, 2.0, 1.0], [0.0, 0.0, 1.0]))
        self.assertEqual((by_id["man_ok"]["is_closed"], by_id["man_open"]["boundary_edges"], by_id["man_open"]["loose_verts"], by_id["man_nm"]["nonmanifold_edges"]), (True, 4, 1, 1))
        self.assertEqual((by_id["man_flip"]["consistent_winding"], by_id["man_flip"]["inconsistent_edges"], by_id["vol_flip"]["is_closed"], by_id["vol_flip"]["volume_is_approximate"]),
                         (False, 4, False, True))
        self.assertTrue(d_res["ok"] and not d_res["all_assertions_passed"])
        self.assertEqual((iso_res["ok"], iso_res["results"][0]["ok"], iso_res["results"][1]["ok"]), (False, False, True))
        self.assertEqual((ref_res["ok"], ref_res["results"][0]["error_code"], ref_res["results"][1]["ok"]), (False, "LIMIT_EXCEEDED", True))
        fb = {r["id"]: r["data"] for r in fb_res["results"]}
        self.assertEqual((fb["fb_touch"]["method"], fb["fb_touch"]["status"], fb["fb_touch"]["mesh_intersecting"]), ("MESH_BVH_APPROX", "CONTACT", False))
        self.assertEqual((fb["fb_pen"]["method"], fb["fb_pen"]["status"], fb["fb_pen"]["mesh_intersecting"]), ("MESH_BVH_APPROX", "OVERLAP", True))
        self.assertEqual((fb["fb_terr"]["method"], fb["fb_terr"]["status"], fb["fb_terr"]["contained"]), ("MESH_BVH_APPROX", "GAP", None))


class FallbackTelemetryTests(unittest.TestCase):
    def test_ast_taxonomy_fable_mutations_aliases_to_mesh_and_lru(self):
        clf = fallback_telemetry.classify_python_script
        ro = clf("import bpy, bmesh\nbm = bmesh.new()\nbm.from_mesh(bpy.data.objects['Cube'].data)\n"
                 "result = sum(f.calc_area() for f in bm.faces)\nbm.free()\n")
        self.assertTrue(ro["is_read_only"] and "READ_ONLY" in ro["tags"] and "angelo_query" in ro["native_hint"])
        ro_ev = clf("import bpy\ndg = bpy.context.evaluated_depsgraph_get()\nev = obj.evaluated_get(dg)\n"
                    "me = ev.to_mesh()\nresult = len(me.vertices)\nev.to_mesh_clear()\n")
        self.assertTrue(ro_ev["is_read_only"] and "READ_ONLY" in ro_ev["tags"])
        cov = clf("import bpy\nm = bpy.data.meshes.new('M')\nm.from_pydata([(0,0,0),(1,0,0),(0,1,0)], [], [(0,1,2)])\n"
                  "bpy.ops.object.join()\nbpy.ops.outliner.orphans_purge()\n",
                  visible_kinds=("mesh_from_data", "objects_join", "orphans_purge"))
        self.assertEqual((cov["native_hint"], "DISCOVERY" in cov["tags"]), ("equivalent native: mesh_from_data / objects_join / orphans_purge", True))
        ergo = clf("import bpy, math\nfor i, obj in enumerate(bpy.context.scene.objects):\n    obj.location = (math.cos(i), math.sin(i), 0.0)\n", prior_rejection=True)
        self.assertTrue({"ERGONOMIC_LOOP", "ERGONOMIC_MATH", "ERGONOMIC_BULK", "RECOVERY_AFTER_REJECTION"} <= set(ergo["tags"]))
        algo = clf("import bmesh\nbm = bmesh.new()\nfor _ in range(3):\n    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0)\nbm.to_mesh(mesh)\n")
        self.assertTrue({"MISSING", "ALGORITHMIC"} <= set(algo["tags"]) and algo["native_hint"] is None)
        shim = clf("angelo.run([{'kind': 'create_primitive'}])\nbpy.ops.custom_addon.special_solver()\n", shim_ops_count=1)
        self.assertEqual((shim["lane"], "PARTIAL" in shim["tags"], clf("def broken(:\n")["parse_ok"]), ("scripted-native", True, False))
        # FABLE-15 & FABLE-29 regressions
        self.assertEqual((clf("import bpy\nbpy.data.objects['Cube'].location.z = 2\n")["is_read_only"],
                          clf("import bpy\nbpy.data.objects['Cube'].location.z = 2\n")["suggested_natives"]), (False, ["transform"]))
        self.assertFalse(clf("import bpy\nbpy.data.objects.get('Cube').select_set(True)\n")["is_read_only"])
        self.assertFalse(clf("obj['prop'] = 1\n")["is_read_only"])
        for src, expected in (("import bpy\nbpy.data.objects['Cube'].modifiers.new('B', 'BEVEL')\n", ["modifier_add"]),
                              ("a.location, b.location = p, q\n", ["transform"]),
                              ("from bpy import ops\nops.object.join()\n", ["objects_join"]),
                              ("from bpy import data\ndata.meshes.new('M')\n", ["mesh_from_data"])):
            self.assertEqual(clf(src)["suggested_natives"], expected)
        tracker = fallback_telemetry.ExecutionLaneTracker()
        tracker.record_native("angelo_query", op_count=3, session_id="s1"); tracker.record_native("angelo_scene_program", op_count=5, session_id="s1")
        tracker.record_python("angelo.run([])\nresult = 1\n", shim_ops_count=2, session_id="s1")
        tracker.record_python("import bpy\nbpy.ops.object.join()\n", prior_rejection=True, session_id="s1")
        s = tracker.session_summary("s1")
        self.assertEqual((s["lanes"], s["total_executions"], s["native_share"], s["native_ops_total"], s["shim_ops_total"]),
                         ({"native": 2, "scripted-native": 1, "raw-python": 1}, 4, 0.5, 8, 2))
        tracker.reset("s1"); self.assertEqual(tracker.session_summary("s1")["total_executions"], 0)
        for i in range(fallback_telemetry.MAX_SESSIONS): tracker.record_native("angelo_query", session_id=f"lru-{i}")
        tracker.record_native("angelo_query", session_id="lru-0"); tracker.record_native("angelo_query", session_id="lru-overflow")
        self.assertEqual((len(tracker._sessions), "lru-0" in tracker._sessions, "lru-1" in tracker._sessions), (fallback_telemetry.MAX_SESSIONS, True, False))


if __name__ == "__main__":
    unittest.main()
