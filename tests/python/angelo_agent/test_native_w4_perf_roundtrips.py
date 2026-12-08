# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wave 4 Track 5: Agent round-trip eliminators and vectorized Python hot paths.

Covers:
* 5A: ``codex_plan`` admitting ``angelo_view`` with bounded view-budget validation; optional ``post_views`` on
  ``angelo_scene_program`` (APPLY-commit-only gating, ``$alias`` resolution, ``VIEW_IMAGE_LIMIT`` enforcement,
  never running on PREVIEW/rollback/validation-error/decline/failure); intra-plan ``$alias`` resolution across
  multi-step Claude (``plan_recovery``) and Codex (``codex_plan``) plans.
* 5B: batch ``names`` (1..16) + safe memoization on ``angelo_blender_api`` (``execution_spec`` + ``api_lookup``);
  batch ``objects`` (1..16) on ``angelo_scene_object`` (``scene_spec`` + ``scene_object_batch``).
* 5C: algorithmic equivalence and performance verification for ``marble_carving``, ``rig_auto_skin``,
  ``face_rig_mesh``, and ``bake_maps_encode``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import struct
import sys
import types
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    api_lookup,
    bake_maps_encode,
    codex_plan,
    execution_spec,
    face_rig_mesh,
    marble_carving,
    plan_recovery,
    plan_validation,
    program_run,
    program_spec,
    scene_object_batch,
    scene_spec,
)
from angelo_agent.claude_evidence import ClaudeVisualEvidence, VIEW_IMAGE_LIMIT  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.scene_read_values import SceneQueryError  # noqa: E402

H1 = "scn:" + "a" * 32 + ":1"
H2 = "scn:" + "b" * 32 + ":2"
H3 = "scn:" + "c" * 32 + ":3"


def _create_program(alias="hero", mode="APPLY", post_views=None):
    args = {
        "mode": mode,
        "operations": [{
            "kind": "create_primitive",
            "parameters": {"primitive": "CUBE", "name": "Hero", "alias": alias},
        }],
    }
    if post_views is not None:
        args["post_views"] = post_views
    return {"tool": "angelo_scene_program", "arguments": args}


def _committed_receipt(alias="hero", handle=H1):
    return {
        "success": True,
        "status": "committed",
        "mode": "APPLY",
        "scene_changed": True,
        "created_objects": {alias: handle},
        "live_revisions": {"status": "COMMITTED", "objects": [{"alias": alias, "handle": handle, "name": "Hero"}]},
        "checks": [],
    }


def _view_receipt(views=("FRONT",)):
    return {
        "success": True,
        "views": [{"view": name, "path": f"/tmp/{name.lower()}.png", "image_id": f"img-{i}"}
                  for i, name in enumerate(views)],
    }


class _FakeReferences:
    def tool_images(self, result):
        out = []
        for entry in (result or {}).get("views") or ():
            if isinstance(entry, dict) and entry.get("image_id"):
                out.append({"id": entry["image_id"], "path": entry.get("path", "")})
        return out


# ---------------------------------------------------------------------------
# 5A. Codex angelo_view, post_views, and intra-plan $alias resolution
# ---------------------------------------------------------------------------


class CodexViewAndPostViewsTests(unittest.TestCase):
    def test_codex_plan_admits_angelo_view_and_enforces_view_budget(self):
        self.assertIn("angelo_view", codex_plan.PLAN_TOOLS)
        evidence = ClaudeVisualEvidence(_FakeReferences())
        ops = [
            _create_program(alias="hero"),
            {"tool": "angelo_view", "arguments": {"views": ["FRONT", "RIGHT"], "targets": ["$hero"]}},
        ]
        screened = plan_validation.screen_plan(ops, codex_plan.PLAN_TOOLS, budget=evidence.problem)
        self.assertEqual(screened.problems, [])
        self.assertEqual(len(screened.operations), 2)
        self.assertEqual(screened.operations[1]["arguments"]["targets"], ["$hero"])

        # Over VIEW_IMAGE_LIMIT (12) is rejected by screen_plan before execution (5 x 3 = 15 > 12).
        too_many = [
            {"tool": "angelo_view", "arguments": {"views": ["FRONT", "BACK", "LEFT"], "shading": "SOLID"}},
            {"tool": "angelo_view", "arguments": {"views": ["RIGHT", "TOP", "ISO"], "shading": "SOLID"}},
            {"tool": "angelo_view", "arguments": {"views": ["FRONT", "BACK", "LEFT"], "shading": "LIT"}},
            {"tool": "angelo_view", "arguments": {"views": ["RIGHT", "TOP", "ISO"], "shading": "LIT"}},
            {"tool": "angelo_view", "arguments": {"views": ["FRONT"], "shading": "WIREFRAME"}},
        ]
        rejected = plan_validation.screen_plan(too_many, codex_plan.PLAN_TOOLS, budget=evidence.problem)
        self.assertTrue(rejected.problems)
        self.assertIn(str(VIEW_IMAGE_LIMIT), "\n".join(rejected.problems))

    def test_post_views_schema_and_alias_validation(self):
        validated = program_spec.validate_program({
            "mode": "APPLY",
            "operations": [{"kind": "create_primitive", "parameters": {"primitive": "CUBE", "alias": "hero"}}],
            "post_views": [
                {"views": ["FRONT", "ISO"], "target": "$hero"},
                {"views": ["TOP"], "targets": ["$hero", H2]},
            ],
        })
        self.assertEqual(len(validated["post_views"]), 2)
        self.assertEqual(validated["post_views"][0]["targets"], ["$hero"])
        self.assertNotIn("target", validated["post_views"][0])
        self.assertEqual(validated["post_views"][1]["targets"], ["$hero", H2])

        # Unknown $alias inside post_views is rejected at validation time.
        with self.assertRaisesRegex(ValueError, "unknown alias"):
            program_spec.validate_program({
                "mode": "APPLY",
                "operations": [{"kind": "create_primitive", "parameters": {"primitive": "CUBE", "alias": "hero"}}],
                "post_views": [{"views": ["FRONT"], "target": "$missing"}],
            })

        # More than MAX_POST_VIEWS entries is rejected.
        with self.assertRaisesRegex(ValueError, f"1-{program_run.MAX_POST_VIEWS}"):
            program_spec.validate_program({
                "mode": "APPLY",
                "operations": [{"kind": "create_primitive", "parameters": {"primitive": "CUBE", "alias": "hero"}}],
                "post_views": [{"views": ["FRONT"]} for _ in range(program_run.MAX_POST_VIEWS + 1)],
            })

        # Empty list is rejected.
        with self.assertRaisesRegex(ValueError, f"1-{program_run.MAX_POST_VIEWS}"):
            program_spec.validate_program({
                "mode": "APPLY",
                "operations": [{"kind": "create_primitive", "parameters": {"primitive": "CUBE", "alias": "hero"}}],
                "post_views": [],
            })

    def test_post_views_budget_counts_against_view_image_limit(self):
        evidence = ClaudeVisualEvidence(_FakeReferences())
        ops = [
            _create_program(post_views=[
                {"views": ["FRONT", "BACK", "LEFT"], "shading": "SOLID"},
                {"views": ["RIGHT", "TOP", "ISO"], "shading": "SOLID"},
                {"views": ["FRONT", "BACK", "LEFT"], "shading": "LIT"},
                {"views": ["RIGHT", "TOP", "ISO"], "shading": "LIT"},
            ]),
            {"tool": "angelo_view", "arguments": {"views": ["FRONT"], "shading": "WIREFRAME"}},
        ]
        # 12 post_views + 1 explicit view = 13 > VIEW_IMAGE_LIMIT (12).
        screened = plan_validation.screen_plan(ops, codex_plan.PLAN_TOOLS, budget=evidence.problem)
        self.assertTrue(screened.problems)
        self.assertIn(str(VIEW_IMAGE_LIMIT), "\n".join(screened.problems))

    def test_post_views_runs_inline_on_apply_commit_and_resolves_alias(self):
        op = _create_program(alias="hero", mode="APPLY", post_views=[
            {"views": ["FRONT", "ISO"], "target": "$hero"},
        ])
        committed = _committed_receipt(alias="hero", handle=H1)
        result_id = id(committed)
        view_calls = []

        def fake_call(view_op):
            view_calls.append(view_op)
            return _view_receipt(view_op["arguments"]["views"])

        evidence = ClaudeVisualEvidence(_FakeReferences())
        out = program_run.run_post_views(op, committed, fake_call, evidence=evidence, in_place=True)
        self.assertIs(out, committed)
        self.assertEqual(id(out), result_id, "in_place=True must preserve ProgramCompletion identity")
        self.assertEqual(len(view_calls), 1)
        self.assertEqual(view_calls[0]["tool"], "angelo_view")
        self.assertEqual(view_calls[0]["arguments"]["targets"], [H1])
        self.assertEqual(len(out["post_views"]), 1)
        self.assertTrue(out["post_views"][0]["success"])
        self.assertEqual(len(out["post_view_images"]), 2)
        self.assertEqual(len(evidence.requests), 2)

    def test_post_views_never_runs_on_preview_rollback_decline_or_failure(self):
        cases = [
            ("preview_mode", _create_program(mode="PREVIEW", post_views=[{"views": ["FRONT"]}]),
             {"success": True, "status": "PREVIEW", "mode": "PREVIEW", "created_objects": {"hero": H1}}),
            ("rolled_back", _create_program(mode="APPLY", post_views=[{"views": ["FRONT"]}]),
             {"success": False, "status": "ROLLED_BACK", "rolled_back": True, "created_objects": {"hero": H1}}),
            ("validation_error", _create_program(mode="APPLY", post_views=[{"views": ["FRONT"]}]),
             {"success": False, "error": "invalid op", "error_code": "VALIDATION", "validation_failed": True}),
            ("declined", _create_program(mode="APPLY", post_views=[{"views": ["FRONT"]}]),
             {"success": False, "error": "The user declined", "declined": True}),
            ("cancelled", _create_program(mode="APPLY", post_views=[{"views": ["FRONT"]}]),
             {"success": False, "error": "cancelled", "cancelled": True}),
            ("generic_failure", _create_program(mode="APPLY", post_views=[{"views": ["FRONT"]}]),
             {"success": False, "ok": False, "status": "FAILED", "error": "boom"}),
        ]
        for label, op, receipt in cases:
            with self.subTest(case=label):
                called = []
                out = program_run.run_post_views(op, receipt, lambda v: called.append(v) or _view_receipt())
                self.assertEqual(called, [], f"post_views must NOT run on {label}")
                self.assertNotIn("post_views", out)

    def test_intra_plan_alias_resolution_claude_and_codex(self):
        # Claude plan_recovery.run_operations: program creates $hero -> view($hero) -> scene_object($hero)
        ops = [
            _create_program(alias="hero", mode="APPLY"),
            {"tool": "angelo_view", "arguments": {"views": ["FRONT"], "targets": ["$hero"]}},
            {"tool": "angelo_scene_object", "arguments": {"object": "$hero"}},
            {"tool": "angelo_scene_object", "arguments": {"objects": ["$hero", H2]}},
        ]
        allowed = {"angelo_scene_program", "angelo_view", "angelo_scene_object"}
        evidence = ClaudeVisualEvidence(_FakeReferences())
        screened = plan_validation.screen_plan(ops, allowed, budget=evidence.problem)
        self.assertEqual(screened.problems, [])

        dispatched = []

        def fake_call(op):
            dispatched.append(op)
            if op["tool"] == "angelo_scene_program":
                return _committed_receipt(alias="hero", handle=H1)
            if op["tool"] == "angelo_view":
                return _view_receipt(op["arguments"]["views"])
            return {"success": True, "object": op["arguments"].get("object"), "objects": op["arguments"].get("objects")}

        run = plan_recovery.run_operations(
            screened.operations, fake_call, lambda: True, evidence, _FakeReferences(), screened=screened)
        self.assertIsNone(run.failure)
        self.assertEqual(len(dispatched), 4)
        self.assertEqual(dispatched[1]["arguments"]["targets"], [H1])
        self.assertEqual(dispatched[2]["arguments"]["object"], H1)
        self.assertEqual(dispatched[3]["arguments"]["objects"], [H1, H2])

        # Preview program alias must NOT be admitted for later steps (refused alone as a lookup).
        bad_ops = [
            _create_program(alias="ghost", mode="PREVIEW"),
            {"tool": "angelo_view", "arguments": {"views": ["FRONT"], "targets": ["$ghost"]}},
        ]
        bad_screen = plan_validation.screen_plan(bad_ops, allowed, budget=evidence.problem)
        self.assertTrue(bad_screen.problems or bad_screen.refused)

        # Runtime fail-closed if committed receipt omitted $hero.
        dispatched.clear()
        run_missing = plan_recovery.run_operations(
            [
                _create_program(alias="hero", mode="APPLY"),
                {"tool": "angelo_view", "arguments": {"views": ["FRONT"], "targets": ["$hero"]}},
            ],
            lambda op: (dispatched.append(op) or {"success": True, "status": "committed", "scene_changed": True}),
            lambda: True, ClaudeVisualEvidence(_FakeReferences()), _FakeReferences(),
        )
        self.assertEqual(len(dispatched), 1, "Unresolved $hero must fail closed before calling angelo_view")
        self.assertEqual(run_missing.failed_lookups, [1])
        self.assertIn("$hero", run_missing.results[1]["error"])

    def test_codex_run_executes_post_views_and_resolves_followup_view_alias(self):
        ops = [
            _create_program(alias="hero", mode="APPLY", post_views=[{"views": ["FRONT"], "target": "$hero"}]),
            {"tool": "angelo_view", "arguments": {"views": ["TOP"], "targets": ["$hero"]}},
        ]
        calls = []

        def fake_native_call(_provider, _context, _fence, tool, arguments):
            calls.append((tool, arguments))
            if tool == "angelo_scene_program":
                return _committed_receipt(alias="hero", handle=H1)
            return _view_receipt(arguments["views"])

        evidence = ClaudeVisualEvidence(_FakeReferences())
        own = codex_plan.OwnCommits([])
        orig_native, orig_current = codex_plan._native_call, codex_plan._current
        try:
            codex_plan._native_call = fake_native_call
            codex_plan._current = lambda *_a: True
            executed, results, failed = codex_plan._run(
                SimpleNamespace(controller=None), SimpleNamespace(), None, ops, own, evidence)
        finally:
            codex_plan._native_call = orig_native
            codex_plan._current = orig_current

        self.assertIsNone(failed)
        self.assertEqual(len(executed), 2)
        self.assertEqual([tool for tool, _ in calls], ["angelo_scene_program", "angelo_view", "angelo_view"])
        self.assertEqual(calls[1][1]["targets"], [H1])
        self.assertEqual(calls[2][1]["targets"], [H1])
        self.assertEqual(len(results[0]["post_views"]), 1)
        self.assertEqual(len(evidence.requests), 2)


# ---------------------------------------------------------------------------
# 5B. Batch angelo_blender_api & angelo_scene_object
# ---------------------------------------------------------------------------


class _FakeProp:
    def __init__(self, ident, ptype="FLOAT", readonly=False):
        self.identifier = ident
        self.type = ptype
        self.is_readonly = readonly
        self.description = f"{ident} prop"
        self.enum_items = []
        self.array_length = 0


class _FakeStruct:
    def __init__(self, ident, props=(), funcs=()):
        self.identifier = ident
        self.name = ident
        self.description = f"{ident} struct"
        self.base = None
        self.properties = list(props)
        self.functions = list(funcs)


class _CountingTypes:
    def __init__(self, mapping):
        self._mapping = mapping
        self.dir_calls = 0
        for k, v in mapping.items():
            setattr(self, k, v)

    def __dir__(self):
        self.dir_calls += 1
        return list(self._mapping.keys())


class _FakeOp:
    def __init__(self, ident):
        self._rna = _FakeStruct(ident, props=[_FakeProp("size", "FLOAT")])
        self.rna_calls = 0
        self.registered = True

    def get_rna_type(self):
        self.rna_calls += 1
        if not self.registered:
            raise KeyError("unregistered")
        return self._rna


class _CountingOps:
    def __init__(self, modules):
        self._modules = modules
        self.dir_calls = 0
        for mod, ops in modules.items():
            setattr(self, mod, SimpleNamespace(**ops))

    def __dir__(self):
        self.dir_calls += 1
        return list(self._modules.keys())


class BatchLookupTests(unittest.TestCase):
    def setUp(self):
        api_lookup.clear_caches()

    def tearDown(self):
        api_lookup.clear_caches()

    def _fake_bpy(self):
        class _Base:
            bl_rna = _FakeStruct("Base")

        class _Obj(_Base):
            bl_rna = _FakeStruct("Object", props=[_FakeProp("location"), _FakeProp("name", "STRING")])

        class _Mesh(_Base):
            bl_rna = _FakeStruct("Mesh", props=[_FakeProp("vertices", "COLLECTION", readonly=True)])

        types_ns = _CountingTypes({"bpy_struct": _Base, "Object": _Obj, "Mesh": _Mesh})
        ops_ns = _CountingOps({"mesh": {"primitive_cube_add": _FakeOp("MESH_OT_primitive_cube_add")}})
        app_ns = SimpleNamespace(version_string="5.3.0")
        return SimpleNamespace(app=app_ns, types=types_ns, ops=ops_ns), types_ns, ops_ns, _Base

    def test_api_lookup_validation_single_and_batch(self):
        single = execution_spec.validate_execution("angelo_blender_api", {"domain": "RNA", "name": "Object"})
        self.assertEqual(single["name"], "Object")
        self.assertNotIn("names", single)

        batch = execution_spec.validate_execution("angelo_blender_api", {"domain": "RNA", "names": ["Object", "Mesh"]})
        self.assertEqual(batch["names"], ["Object", "Mesh"])
        self.assertNotIn("name", batch)

        for bad in (
            {"domain": "RNA"},
            {"domain": "RNA", "name": "Object", "names": ["Mesh"]},
            {"domain": "RNA", "names": []},
            {"domain": "RNA", "names": ["Object", "Object"]},
            {"domain": "RNA", "names": [f"T{i}" for i in range(execution_spec.MAX_API_BATCH + 1)]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                execution_spec.validate_execution("angelo_blender_api", bad)

    def test_api_lookup_batch_execution_and_memoization(self):
        bpy, types_ns, ops_ns, _base_cls = self._fake_bpy()
        prev_bpy = sys.modules.get("bpy")
        sys.modules["bpy"] = bpy
        try:
            # Single backwards-compatible lookup + listing populates _type_names cache once.
            one = api_lookup.execute({"domain": "RNA", "name": "Object"})
            self.assertEqual(one["domain"], "RNA")
            self.assertEqual(one["name"], "Object")
            listing = api_lookup.execute({"domain": "RNA", "name": ""})
            self.assertIn("Object", listing["items"])
            self.assertEqual(types_ns.dir_calls, 1)

            # Repeated listing & batch lookup reuse memoized _type_names (dir_calls stays 1!) and capture per-item error.
            api_lookup.execute({"domain": "RNA", "name": ""})
            batch = api_lookup.execute({"domain": "RNA", "names": ["Object", "Mesh", "NoSuchType"]})
            self.assertEqual(batch["names"], ["Object", "Mesh", "NoSuchType"])
            self.assertEqual(batch["results"]["Object"]["name"], "Object")
            self.assertEqual(batch["results"]["Mesh"]["name"], "Mesh")
            self.assertIn("error", batch["results"]["NoSuchType"])
            self.assertEqual(types_ns.dir_calls, 1, "_type_names(bpy) must be memoized across repeated calls")

            # Operator lookup memoizes listings without re-scanning dir(bpy.ops), and reads the RNA fresh each time:
            # an operator's RNA is a non-owning wrapper an add-on reload frees (AUD-W4-02).
            op1 = api_lookup.execute({"domain": "RNA", "name": "mesh.primitive_cube_add"})
            op2 = api_lookup.execute({"domain": "RNA", "name": "mesh.primitive_cube_add"})
            self.assertEqual(op1["name"], op2["name"])
            self.assertLessEqual(ops_ns.dir_calls, 1)
            fake_op = ops_ns.mesh.primitive_cube_add
            self.assertEqual(fake_op.rna_calls, 2)
            self.assertNotIn("rna", api_lookup._OPS_CACHE)
            fake_op.registered = False   # Unregistered since its module was listed.
            self.assertIsNone(api_lookup._operator(bpy, "mesh.primitive_cube_add"))
            self.assertNotIn("mesh", api_lookup._OPS_CACHE["submodules"], "listing evicted for the next lookup")
            fake_op.registered = True

            # clear_caches forces a fresh scan on the next listing.
            api_lookup.clear_caches()
            api_lookup.execute({"domain": "RNA", "name": ""})
            self.assertEqual(types_ns.dir_calls, 2)

            # Adding a new bpy_struct subclass invalidates _type_names cache automatically.
            class _Camera(_base_cls):
                bl_rna = _FakeStruct("Camera")
            types_ns._mapping["Camera"] = _Camera
            types_ns.Camera = _Camera
            refreshed = api_lookup.execute({"domain": "RNA", "name": ""})
            self.assertIn("Camera", refreshed["items"])
            self.assertEqual(types_ns.dir_calls, 3)
        finally:
            if prev_bpy is None:
                sys.modules.pop("bpy", None)
            else:
                sys.modules["bpy"] = prev_bpy

    def test_scene_object_batch_validation_and_dispatch(self):
        single = scene_spec.validate_scene("angelo_scene_object", {"object": H1})
        self.assertEqual(single["object"], H1)
        batch = scene_spec.validate_scene("angelo_scene_object", {"objects": [H1, H2], "sections": ["TRANSFORM"]})
        self.assertEqual(batch["objects"], [H1, H2])

        for bad in (
            {},
            {"object": H1, "objects": [H2]},
            {"objects": []},
            {"objects": [H1, H1]},
            {"objects": ["scn:" + f"{i:032x}" + ":1" for i in range(scene_spec.MAX_OBJECT_BATCH + 1)]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                scene_spec.validate_scene("angelo_scene_object", bad)

        # Dispatch via scene_object_batch.execute_batch
        def inspect_one(_window, _tool, args):
            handle = args["object"]
            if handle == H3:
                raise RefusalError("Object not found", code="VALIDATION")
            return {"document_epoch": 7, "handle": handle, "sections": args["sections"]}

        res = scene_object_batch.execute_batch(
            object(), {"objects": [H1, H2, H3], "sections": ["TRANSFORM"], "limit": 10},
            execute_single=inspect_one)
        self.assertTrue(res["batch"])
        self.assertEqual(res["document_epoch"], 7)
        self.assertEqual(res["count"], 3)
        self.assertEqual(res["results"][H1]["handle"], H1)
        self.assertEqual(res["results"][H2]["handle"], H2)
        self.assertEqual(res["results"][H3]["error_code"], "VALIDATION")

        # Epoch change mid-batch fails closed.
        epochs = iter([7, 8])
        with self.assertRaises(SceneQueryError):
            scene_object_batch.execute_batch(
                object(), {"objects": [H1, H2], "sections": ["TRANSFORM"], "limit": 10},
                execute_single=lambda _w, _t, a: {"document_epoch": next(epochs), "handle": a["object"]})


# ---------------------------------------------------------------------------
# 5C. Vectorized Python hot-path parity tests
# ---------------------------------------------------------------------------


def _scalar_marble_chips(columns, rows, inset=0.0, veins=False):
    """Reference analytic scalar implementation of marble_carving.chips."""
    rnd = marble_carving.Random(marble_carving.SEED)
    left, bottom, width, height = marble_carving.BLOCK
    step_x, step_y = width / columns, height / rows
    chamfer = marble_carving.CORNER * (1 - math.sqrt(0.5))
    points = []
    for j in range(rows + 1):
        line = []
        for i in range(columns + 1):
            edge = i in (0, columns) or j in (0, rows)
            jx = 0.0 if edge else (rnd() - 0.5) * step_x * 0.55
            jy = 0.0 if edge else (rnd() - 0.5) * step_y * 0.55
            x, y = left + i * step_x + jx, bottom + j * step_y + jy
            if i in (0, columns) and j in (0, rows):
                x += chamfer if i == 0 else -chamfer
                y += chamfer if j == 0 else -chamfer
            line.append((x, y))
        points.append(line)

    def stone(pt, shade):
        t = min(1.0, math.dist(pt, marble_carving.STONE_CENTRE) / marble_carving.STONE_RADIUS)
        for (s0, c0), (s1, c1) in zip(marble_carving.STONE, marble_carving.STONE[1:]):
            if t <= s1:
                f = (t - s0) / (s1 - s0)
                return tuple(min(1.0, (c0[k] + (c1[k] - c0[k]) * f) * shade) for k in range(3)) + (1.0,)
        return marble_carving.STONE[-1][1] + (1.0,)

    def do_inset(tri):
        a, b, c = tri
        la, lb, lc = math.dist(b, c), math.dist(c, a), math.dist(a, b)
        p = la + lb + lc
        area = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2
        if p <= 0 or area <= 0:
            return None
        rad = 2 * area / p
        if rad <= inset:
            return None
        ctr = ((la * a[0] + lb * b[0] + lc * c[0]) / p, (la * a[1] + lb * b[1] + lc * c[1]) / p)
        k = (rad - inset) / rad
        return tuple((ctr[0] + (pt[0] - ctr[0]) * k, ctr[1] + (pt[1] - ctr[1]) * k) for pt in tri)

    def clip(s, e, tri):
        lo, hi = 0.0, 1.0
        dx, dy = e[0] - s[0], e[1] - s[1]
        for k in range(3):
            a, b = tri[k], tri[(k + 1) % 3]
            nx, ny = -(b[1] - a[1]), b[0] - a[0]
            num = nx * (s[0] - a[0]) + ny * (s[1] - a[1])
            den = nx * dx + ny * dy
            if abs(den) < 1e-12:
                if num < 0:
                    return None
                continue
            t = -num / den
            if den > 0:
                lo = max(lo, t)
            else:
                hi = min(hi, t)
            if lo > hi:
                return None
        return ((s[0] + dx * lo, s[1] + dy * lo), (s[0] + dx * hi, s[1] + dy * hi))

    vlines = []
    if veins:
        for data, w in marble_carving.VEINS:
            pts = [(x, marble_carving.SIZE - y) for x, y in marble_carving.polyline(data)]
            vlines.extend((a, b, w) for a, b in zip(pts, pts[1:]))

    built = []
    for j in range(rows):
        for i in range(columns):
            a, b, c, d = points[j][i], points[j][i + 1], points[j + 1][i + 1], points[j + 1][i]
            for tri in (((a, b, c), (a, c, d)) if (i + j) % 2 else ((a, b, d), (b, c, d))):
                centre = (sum(p[0] for p in tri) / 3, sum(p[1] for p in tri) / 3)
                order = math.dist(centre, marble_carving.CENTRE) + rnd() * 260
                shade = 1.0 + (rnd() - 0.5) * 0.05
                face = do_inset(tri) if inset else None
                pos = [(p[0], p[1], 0.0) for p in tri]
                cols = [stone(p, shade) for p in tri]
                if face is not None:
                    cols = [tuple(c[k] + (marble_carving.EDGE[k] - c[k]) * marble_carving.EDGE_MIX for k in range(3)) + (1.0,)
                            for c in cols]
                idxs = [(0, 1, 2)]
                if face is not None:
                    pos.extend((p[0], p[1], 0.0) for p in face)
                    cols.extend(stone(p, shade) for p in face)
                    idxs.append((3, 4, 5))
                for s, e, w in vlines:
                    seg = clip(s, e, tri)
                    if seg is None:
                        continue
                    (x1, y1), (x2, y2) = seg
                    ln = math.dist((x1, y1), (x2, y2))
                    if ln < 1e-6:
                        continue
                    nx, ny = -(y2 - y1) / ln * w / 2, (x2 - x1) / ln * w / 2
                    st = len(pos)
                    pos.extend([(x1 - nx, y1 - ny, 0.0), (x2 - nx, y2 - ny, 0.0),
                                (x2 + nx, y2 + ny, 0.0), (x1 + nx, y1 + ny, 0.0)])
                    cols.extend([marble_carving.VEIN] * 4)
                    idxs.extend([(st, st + 1, st + 2), (st, st + 2, st + 3)])
                built.append((order, marble_carving.Chip(centre, marble_carving.Mesh(tuple(pos), tuple(cols), tuple(idxs)))))
    built.sort(key=lambda item: item[0], reverse=True)
    return tuple(chip for _, chip in built)


def _naive_parts(count, triangles, same=None):
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if not count or not len(triangles):
        return []
    if same is not None:
        triangles = same[triangles]
    labels = np.arange(count)
    while True:
        low = labels[triangles].min(axis=1)
        new = labels.copy()
        for col in range(3):
            np.minimum.at(new, triangles[:, col], low)
        new = new[new]
        if np.array_equal(new, labels):
            break
        labels = new
    used = np.zeros(count, dtype=bool)
    used[triangles.ravel()] = True
    if same is not None:
        labels, used = labels[same], used[same]
    indices = np.flatnonzero(used)
    order = np.argsort(labels[indices], kind="stable")
    indices = indices[order]
    cuts = np.flatnonzero(np.diff(labels[indices])) + 1
    found = np.split(indices, cuts)
    found.sort(key=len, reverse=True)
    return found


def _naive_open_loops(triangles):
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if not len(triangles):
        return []
    edges = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
    keys = np.sort(edges, axis=1)
    _u, inv, counts = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
    boundary = edges[counts[inv.ravel()] == 1]
    if not len(boundary):
        return []
    following = {}
    for a, b in boundary:
        following.setdefault(int(a), []).append(int(b))
    loops, seen = [], set()
    for start in list(following):
        if start in seen:
            continue
        loop, vertex = [], start
        while vertex not in seen and vertex in following:
            seen.add(vertex)
            loop.append(vertex)
            nexts = [v for v in following[vertex] if v not in seen]
            if not nexts:
                break
            vertex = nexts[0]
        if len(loop) >= 3:
            loops.append(np.array(loop, dtype=np.int64))
    return loops


def _decode_exr(data, height, width, channels, depth):
    offset = 8
    while data[offset] != 0:
        end_name = data.index(b"\0", offset)
        end_type = data.index(b"\0", end_name + 1)
        size = struct.unpack("<i", data[end_type + 1:end_type + 5])[0]
        offset = end_type + 5 + size
    header_end = offset + 1
    n_blocks = -(-height // 16)
    offsets = struct.unpack(f"<{n_blocks}Q", data[header_end:header_end + 8 * n_blocks])
    dtype = "<f2" if depth == 16 else "<f4"
    itemsize = 2 if depth == 16 else 4
    rows = []
    for off in offsets:
        start, sz = struct.unpack("<ii", data[off:off + 8])
        body = data[off + 8:off + 8 + sz]
        lines = min(16, height - start)
        raw_len = lines * channels * width * itemsize
        if sz == raw_len:
            raw = body
        else:
            buf = np.frombuffer(zlib.decompress(body), dtype=np.uint8).copy()
            # Reverse OpenEXR predictor & interleaving
            for i in range(1, len(buf)):
                buf[i] = (int(buf[i - 1]) + int(buf[i]) - 128) & 0xFF
            half = (len(buf) + 1) // 2
            out = np.empty_like(buf)
            out[0::2] = buf[:half]
            out[1::2] = buf[half:]
            raw = out.tobytes()
        rows.append(np.frombuffer(raw, dtype=dtype).reshape(lines, channels, width))
    planar = np.concatenate(rows, axis=0)
    names = {1: "Y", 2: "YA", 3: "RGB", 4: "RGBA"}[channels]
    order = sorted(range(channels), key=lambda idx: names[idx])
    inv = [order.index(i) for i in range(channels)]
    return np.stack([planar[:, inv[i]] for i in range(channels)], axis=-1)[::-1]


class HotPathParityTests(unittest.TestCase):
    def test_marble_carving_vectorized_matches_scalar_reference(self):
        for args in ((8, 8, 5.0, True), (4, 4, 0.0, False)):
            with self.subTest(args=args):
                marble_carving.chips.cache_clear()
                got = marble_carving.chips(*args)
                want = _scalar_marble_chips(*args)
                self.assertEqual(len(got), len(want))
                for a, b in zip(got, want):
                    self.assertAlmostEqual(a.centre[0], b.centre[0], places=10)
                    self.assertAlmostEqual(a.centre[1], b.centre[1], places=10)
                    self.assertEqual(a.mesh.indices, b.mesh.indices)
                    self.assertEqual(len(a.mesh.positions), len(b.mesh.positions))
                    for pa, pb in zip(a.mesh.positions, b.mesh.positions):
                        for u, v in zip(pa, pb):
                            self.assertAlmostEqual(u, v, places=10)
                    for ca, cb in zip(a.mesh.colours, b.mesh.colours):
                        for u, v in zip(ca, cb):
                            self.assertAlmostEqual(u, v, places=12)

    def test_rig_auto_skin_bulk_weights_matches_python_fallback(self):
        # Load rig_auto_skin with stub bpy on host Python (no Blender required).
        stub_bpy = types.ModuleType("bpy")
        stub_bpy.data = SimpleNamespace(objects=[], collections=[], texts=[])
        prev_bpy = sys.modules.get("bpy")
        sys.modules["bpy"] = stub_bpy
        try:
            sys.modules.pop("angelo_agent.rig_auto_skin", None)
            from angelo_agent import rig_auto_skin
        finally:
            if prev_bpy is None:
                sys.modules.pop("bpy", None)
            else:
                sys.modules["bpy"] = prev_bpy

        # Build synthetic vertex weights with unweighted verts, 0.0 weights, multi-group verts, and non-deform groups.
        v_specs = [
            [(0, 0.75), (2, 0.25)],      # v0: deform 0 + non-deform 2
            [(1, 0.0)],                  # v1: zero weight on deform 1 -> unweighted!
            [],                          # v2: no groups -> unweighted!
            [(0, 0.5), (1, 0.5)],        # v3: two deform groups
            [(2, 1.0)],                  # v4: only non-deform -> unweighted!
            [(1, 0.125), (99, 0.5)],     # v5: deform 1 + stale out-of-range group 99
        ]
        verts = [
            SimpleNamespace(index=i, groups=[SimpleNamespace(group=g, weight=float(np.float32(w))) for g, w in gs])
            for i, gs in enumerate(v_specs)
        ]
        records = np.array(
            [(i, g, w) for i, gs in enumerate(v_specs) for g, w in gs],
            dtype=rig_auto_skin._WEIGHT_DTYPE,
        ).tobytes()
        vgroups = [
            SimpleNamespace(index=0, name="DEF-spine"),
            SimpleNamespace(index=1, name="DEF-head"),
            SimpleNamespace(index=2, name="UserPin"),
            SimpleNamespace(index=3, name="DEF-unused"),
        ]
        rig = SimpleNamespace(data=SimpleNamespace(bones=[
            SimpleNamespace(name="DEF-spine", use_deform=True),
            SimpleNamespace(name="DEF-head", use_deform=True),
            SimpleNamespace(name="DEF-unused", use_deform=True),
            SimpleNamespace(name="CTRL-root", use_deform=False),
        ]))

        def make_obj(raw_attr):
            mesh = SimpleNamespace(vertices=verts)
            if raw_attr is not None:
                mesh.angelo_vertex_group_weights = raw_attr
            return SimpleNamespace(
                data=mesh, vertex_groups=vgroups, modifiers=[],
                parent=None, parent_type="OBJECT", parent_bone="",
                matrix_parent_inverse=np.eye(4), matrix_basis=np.eye(4), matrix_world=np.eye(4),
            )

        obj_py = make_obj(None)
        obj_bulk = make_obj(records)
        obj_sentinel = make_obj(b"\0")  # INT_MAX overflow sentinel -> falls back cleanly

        self.assertEqual(rig_auto_skin.unweighted(obj_py, rig), 3)
        self.assertEqual(rig_auto_skin.unweighted(obj_bulk, rig), 3)
        self.assertEqual(rig_auto_skin.unweighted(obj_sentinel, rig), 3)

        deform = rig_auto_skin.deform_names(rig)
        snap_py, snap_bulk, snap_sent = (
            rig_auto_skin.Snapshot(obj_py),
            rig_auto_skin.Snapshot(obj_bulk),
            rig_auto_skin.Snapshot(obj_sentinel),
        )
        snap_py.keep_groups(deform)
        snap_bulk.keep_groups(deform)
        snap_sent.keep_groups(deform)
        self.assertEqual(snap_bulk.weights, snap_py.weights)
        self.assertEqual(snap_sent.weights, snap_py.weights)
        self.assertEqual(snap_bulk.weights["DEF-unused"], ([], []))

    def test_face_rig_mesh_parts_and_open_loops_bit_identical(self):
        # 1. Shuffled multi-component mesh + unused vertices + degenerate tri + welded seams.
        rng = np.random.default_rng(123)
        # Build a 30-step chain component, a 10x10 grid with a hole, and an isolated degenerate tri.
        chain_tris = np.array([[i, i + 1, i + 2] for i in range(0, 60)], dtype=np.int64)
        offset = 70
        grid_tris = []
        for j in range(10):
            for i in range(10):
                if 3 <= i < 6 and 3 <= j < 6:
                    continue
                v0 = offset + j * 11 + i
                grid_tris.append((v0, v0 + 1, v0 + 12))
                grid_tris.append((v0, v0 + 12, v0 + 11))
        grid_tris = np.array(grid_tris, dtype=np.int64)
        degen = np.array([[210, 210, 210]], dtype=np.int64)
        n_verts = 220
        all_tris = np.concatenate([chain_tris, grid_tris, degen], axis=0)
        perm = rng.permutation(n_verts)
        shuf_tris = perm[all_tris]

        got_parts = face_rig_mesh.parts(n_verts, shuf_tris)
        want_parts = _naive_parts(n_verts, shuf_tris)
        self.assertEqual(len(got_parts), len(want_parts))
        for a, b in zip(got_parts, want_parts):
            np.testing.assert_array_equal(a, b)

        # Welded seams (`same` merges vertex 65 into vertex 0 of chain)
        same = np.arange(n_verts, dtype=np.int64)
        same[perm[offset]] = perm[0]
        got_welded = face_rig_mesh.parts(n_verts, shuf_tris, same=same)
        want_welded = _naive_parts(n_verts, shuf_tris, same=same)
        self.assertEqual(len(got_welded), len(want_welded))
        for a, b in zip(got_welded, want_welded):
            np.testing.assert_array_equal(a, b)

        # open_loops bit-identical order and vertices on grid with hole
        got_loops = face_rig_mesh.open_loops(grid_tris)
        want_loops = _naive_open_loops(grid_tris)
        self.assertEqual(len(got_loops), len(want_loops))
        self.assertEqual(len(got_loops), 2)  # outer border + inner hole
        for a, b in zip(got_loops, want_loops):
            np.testing.assert_array_equal(a, b)

        # Fallback path when indices >= 2**32
        big = grid_tris + (1 << 33)
        got_big = face_rig_mesh.open_loops(big)
        want_big = _naive_open_loops(big)
        self.assertEqual(len(got_big), len(want_big))
        for a, b in zip(got_big, want_big):
            np.testing.assert_array_equal(a, b)

    def test_bake_maps_encode_parallel_exr_and_fast_png_roundtrip(self):
        rng = np.random.default_rng(19)
        # 128x256x4 triggers multi-block parallel ThreadPoolExecutor in write_exr (>= 64 KiB, 8 blocks).
        img = rng.random((128, 256, 4), dtype=np.float32)
        img[..., 3] = np.clip(img[..., 3] * 0.8 + 0.2, 0.0, 1.0)

        self.assertEqual(bake_maps_encode.LEVEL, 3)
        self.assertGreater(bake_maps_encode._exr_workers(128, 256, 4, 2), 1)

        # EXR 16-bit & 32-bit, straight and premultiplied
        for depth, premul in ((16, False), (16, True), (32, False), (32, True)):
            with self.subTest(depth=depth, premultiply=premul):
                raw = bake_maps_encode.exr_bytes(img, depth=depth, premultiply=premul)
                decoded = _decode_exr(raw, 128, 256, 4, depth)
                expected = img.copy()
                if premul:
                    expected[..., :3] *= expected[..., 3:4]
                np.testing.assert_allclose(decoded, expected, atol=1e-3 if depth == 16 else 0.0)

        # PNG 8-bit & 16-bit (1, 3, 4 channels; sRGB + linear)
        for ch, depth, colour in ((1, 8, False), (3, 16, False), (4, 8, True), (4, 16, True)):
            with self.subTest(ch=ch, depth=depth, colour=colour):
                sub = img[:16, :32, :ch].copy()
                data = bake_maps_encode.png_bytes(sub, depth=depth, colour=colour)
                self.assertTrue(data.startswith(bake_maps_encode.PNG_SIGNATURE))
                # Verify CRC32 & decompress cleanly
                pos, idat = 8, bytearray()
                while pos < len(data):
                    ln = struct.unpack(">I", data[pos:pos + 4])[0]
                    kind = data[pos + 4:pos + 8]
                    body = data[pos + 8:pos + 8 + ln]
                    crc = struct.unpack(">I", data[pos + 8 + ln:pos + 12 + ln])[0]
                    self.assertEqual(crc, zlib.crc32(kind + body) & 0xFFFFFFFF)
                    if kind == b"IDAT":
                        idat.extend(body)
                    pos += 12 + ln
                raw_rows = np.frombuffer(zlib.decompress(bytes(idat)), dtype=np.uint8).reshape(16, -1)
                rows = raw_rows[:, 1:].copy()
                for r in range(16):
                    if raw_rows[r, 0] == 2:
                        rows[r] = (rows[r].astype(np.uint16) + rows[r - 1].astype(np.uint16)).astype(np.uint8)
                vals = (rows.view(">u2") if depth == 16 else rows).reshape(16, 32, ch).astype(np.float64)
                vals /= 65535.0 if depth == 16 else 255.0
                expected = bake_maps_encode.srgb_encode(sub) if colour else sub.copy()
                if colour and ch == 4:
                    expected[..., 3] = sub[..., 3]
                np.testing.assert_allclose(vals[::-1], expected, atol=0.5 / (65535 if depth == 16 else 255) + 1e-6)


if __name__ == "__main__":
    unittest.main()
