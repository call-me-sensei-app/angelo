# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Wave 2B-1: Selectors v2 wiring, per-clause diagnostics & topology result handles."""

import suite_isolation  # noqa: F401

import ast
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    action_selectors_v2 as sel2,
    v330_selector_handles as sh_rt,
    v330_selector_handles_spec as sh_spec,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.action_schemas import ACTION_SCHEMAS  # noqa: E402
from angelo_agent.program_spec import validate_program  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

OBJ = "scn:" + "a" * 32 + ":7"
REV = "b" * 64
ADDON_DIR = ADDON_PARENT / "angelo_agent"


class _FakeObj:
    def __init__(self, name, obj_type, session_uid, data, matrix_world=None):
        self.name, self.type, self.session_uid = name, obj_type, session_uid
        self.data, self.matrix_world = data, matrix_world


def _cube_mesh_fixture():
    """Duck-typed Blender Object-mode Mesh (8 verts, 12 edges, 6 polygons) for pure host tests."""
    coords = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
              (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
    verts = [SimpleNamespace(index=i, co=c, normal=(c[0] * 0.577, c[1] * 0.577, c[2] * 0.577), select=(i >= 4))
             for i, c in enumerate(coords)]
    epairs = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]
    edges = [SimpleNamespace(index=i, vertices=ab, use_seam=(i in (4, 5)), select=(i in (4, 5, 6, 7)))
             for i, ab in enumerate(epairs)]
    fdefs = [
        ((0, 1, 2, 3), (0, 0, -1), (0, 0, -1), 0, False),
        ((4, 5, 6, 7), (0, 0, 1), (0, 0, 1), 1, True),
        ((0, 1, 5, 4), (0, -1, 0), (0, -1, 0), 0, False),
        ((1, 2, 6, 5), (1, 0, 0), (1, 0, 0), 0, False),
        ((2, 3, 7, 6), (0, 1, 0), (0, 1, 0), 0, False),
        ((3, 0, 4, 7), (-1, 0, 0), (-1, 0, 0), 0, False),
    ]
    polys = [SimpleNamespace(index=i, vertices=vs, center=ctr, normal=nrm, area=4.0, material_index=mid,
                             use_smooth=False, select=sel)
             for i, (vs, ctr, nrm, mid, sel) in enumerate(fdefs)]
    sharp_attr = SimpleNamespace(domain="EDGE", data=[SimpleNamespace(value=(i in (4, 5, 6, 7))) for i in range(12)])
    face_attr = SimpleNamespace(domain="FACE", data=[SimpleNamespace(value=(i == 1)) for i in range(6)])
    corner_attr = SimpleNamespace(domain="CORNER", data=[SimpleNamespace(value=1) for _ in range(24)])
    mesh = SimpleNamespace(
        vertices=verts, edges=edges, polygons=polys,
        materials=[SimpleNamespace(name="MatBody"), SimpleNamespace(name="MatTop")],
        attributes={"sharp_edge": sharp_attr, "top_flag": face_attr, "uv_corner": corner_attr},
    )
    return _FakeObj("Cube", "MESH", 101, mesh, None)


class _FakeContext:
    def __init__(self, obj, step=0):
        self.topology_versions = {obj: step}
        self.result_sets = {}
        self.extras = {}


class TestWave2BHygieneAndLimits(unittest.TestCase):
    def test_no_numpy_and_no_blender_in_pure_modules(self):
        pure = (
            "angelo_agent.v330_selector_handles_spec",
            "angelo_agent.action_selectors_v2",
            "angelo_agent.action_schemas",
            "angelo_agent.action_catalog",
            "angelo_agent.action_mesh_hygiene_spec",
            "angelo_agent.action_operator_spec",
        )
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            + "".join(f"import {m}\n" for m in pure)
            + "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_line_limits_spdx_and_no_star_imports(self):
        limits = {
            "v330_selector_handles_spec.py": 320,
            "v330_selector_handles.py": 420,
            "action_selectors_v2.py": 450,
            "action_schemas.py": 500,
            "action_catalog.py": 500,
            "action_mesh.py": 500,
            "action_mesh_hygiene_ops.py": 500,
            "action_mesh_hygiene_spec.py": 300,
            "action_char_precision_ops.py": 300,
            "action_operators.py": 500,
            "action_operator_spec.py": 500,
            "action_context.py": 410,
        }
        for name, limit in limits.items():
            path = ADDON_DIR / name
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            with self.subTest(file=name):
                self.assertLessEqual(len(lines), limit, f"{name} has {len(lines)} lines (>{limit})")
                self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0])
                self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1])
                for node in ast.walk(ast.parse(text)):
                    if isinstance(node, ast.ImportFrom):
                        self.assertFalse(any(a.name == "*" for a in node.names))


class TestWave2BSchemasAndValidation(unittest.TestCase):
    def test_all_nine_verbs_expose_selector_expect_count_and_out(self):
        verbs = ("mesh_extrude", "mesh_inset", "mesh_bevel", "mesh_subdivide", "mesh_delete",
                 "mesh_bridge_fill", "mesh_set_flow", "mesh_smart_extrude", "operator_run")
        for kind in verbs:
            props = ACTION_SCHEMAS[kind]["properties"]
            with self.subTest(kind=kind):
                self.assertIn("selector", props)
                self.assertIn("expect_count", props)
                self.assertIn("out", props)
        self.assertIn("selector_domain", ACTION_SCHEMAS["operator_run"]["properties"])

    def test_selector_v2_and_out_validation_on_all_verbs(self):
        valid_ops = [
            {"kind": "mesh_inset", "target": OBJ, "parameters": {
                "selector": {"normal": {"dir": [0, 0, 1]}}, "expect_count": 1,
                "out": {"inner": "$panel", "rim": "$rim"},
            }},
            {"kind": "mesh_extrude", "target": OBJ, "parameters": {
                "translation": [0, 0, 0.5],
                "selector": {"result_set": "$panel"},
                "out": {"cap": "$cap", "side": "$walls"},
            }},
            {"kind": "mesh_bevel", "target": OBJ, "parameters": {
                "offset": 0.05,
                "selector": {"flag": "SHARP", "all_of": [{"range": {"axis": "Z", "min": 0.5}}]},
                "expect_count": {"min": 1, "max": 12},
                "out": "$bev1",
            }},
            {"kind": "mesh_subdivide", "target": OBJ, "parameters": {
                "selector": {"result_set": "$bev1.new_faces"}, "cuts": 1, "out": {"new_faces": "$sub_f"},
            }},
            {"kind": "mesh_delete", "target": OBJ, "parameters": {
                "selector": {"normal": {"dir": [0, 0, -1]}}, "out": {"boundary_edges": "$hole_rim"},
            }},
            {"kind": "mesh_bridge_fill", "target": OBJ, "parameters": {
                "operation": "CAP_HOLES", "auto_boundary_loops": False,
                "selector": {"result_set": "$hole_rim"}, "out": {"new_faces": "$cap_fill"},
            }},
            {"kind": "mesh_set_flow", "target": OBJ, "parameters": {
                "selector": {"flag": "SHARP"}, "out": {"selected_edges": "$flowed"},
            }},
            {"kind": "mesh_smart_extrude", "target": OBJ, "parameters": {
                "selector": {"all_of": [{"any_of": [{"material": "MatTop"}, {"range": {"axis": "Z", "max": -0.5}}]},
                                        {"not": {"material_index": 0}}]},
                "distance": 0.2, "out": {"cap": "$smart_cap", "side": "$smart_side"},
            }},
            {"kind": "operator_run", "target": OBJ, "parameters": {
                "operator": "mesh.mark_sharp",
                "selector": {"angle": {"min_deg": 60}}, "selector_domain": "EDGE",
                "expect_count": {"min": 1}, "out": {"selected_edges": "$sharp_e"},
            }},
        ]
        for op in valid_ops:
            with self.subTest(kind=op["kind"]):
                canon = validate_operation(op)
                self.assertEqual(validate_operation(canon), canon)
                if op["kind"] == "operator_run":
                    self.assertEqual(canon["parameters"]["select"], "SELECTOR")

    def test_backward_compatibility_and_conflict_refusals(self):
        # Legacy forms stay untouched and omit new keys when not provided
        legacy_ext = validate_operation({"kind": "mesh_extrude", "target": OBJ,
                                         "parameters": {"face_indices": [0], "translation": [0, 0, 1]}})
        self.assertNotIn("selector", legacy_ext["parameters"])
        self.assertNotIn("out", legacy_ext["parameters"])
        # Chained program passes validate_program cleanly ($panel/$rim are NOT object aliases!)
        prog = validate_program("angelo_scene_program", {
            "mode": "APPLY",
            "operations": [
                {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "box"}},
                {"kind": "mesh_inset", "target": "$box", "parameters": {
                    "selector": {"normal": {"dir": [0, 0, 1]}}, "out": {"inner": "$panel", "rim": "$rim"},
                }},
                {"kind": "mesh_extrude", "target": "$box", "parameters": {
                    "selector": {"result_set": "$panel"}, "translation": [0, 0, 0.4],
                    "out": {"cap": "$cap", "side": "$walls"},
                }},
            ],
        })
        self.assertEqual(len(prog["operations"]), 3)

        bad_ops = [
            # Conflicting selector + face_indices / face_selector / edge_indices
            {"kind": "mesh_extrude", "target": OBJ, "parameters": {
                "face_indices": [0], "selector": {"normal": {"dir": [0, 0, 1]}}, "translation": [0, 0, 1]}},
            {"kind": "mesh_bevel", "target": OBJ, "parameters": {
                "edge_indices": [0], "selector": {"flag": "SHARP"}}},
            {"kind": "mesh_bridge_fill", "target": OBJ, "parameters": {
                "operation": "CAP_HOLES", "edge_indices": [0], "selector": {"flag": "BOUNDARY"}}},
            # Missing all selectors
            {"kind": "mesh_inset", "target": OBJ, "parameters": {}},
            {"kind": "mesh_bevel", "target": OBJ, "parameters": {}},
            # Conflicting expect + expect_count
            {"kind": "mesh_inset", "target": OBJ, "parameters": {
                "selector": {"normal": {"dir": [0, 0, 1]}, "expect": {"exactly": 1}}, "expect_count": 1}},
            # Invalid out specs
            {"kind": "mesh_inset", "target": OBJ, "parameters": {
                "selector": {"normal": {"dir": [0, 0, 1]}}, "out": {}}},
            {"kind": "mesh_inset", "target": OBJ, "parameters": {
                "selector": {"normal": {"dir": [0, 0, 1]}}, "out": {"bad_slot": "$x"}}},
            {"kind": "mesh_inset", "target": OBJ, "parameters": {
                "selector": {"normal": {"dir": [0, 0, 1]}}, "out": {"inner": "no_dollar"}}},
            {"kind": "mesh_inset", "target": OBJ, "parameters": {
                "selector": {"normal": {"dir": [0, 0, 1]}}, "out": {"inner": "$dup", "rim": "$dup"}}},
            # Invalid operator_run combos
            {"kind": "operator_run", "target": OBJ, "parameters": {
                "operator": "mesh.subdivide", "selector_domain": "FACE"}},
            {"kind": "operator_run", "target": OBJ, "parameters": {
                "operator": "mesh.subdivide", "select": "ALL", "selector": {"normal": {"dir": [0, 0, 1]}}}},
            {"kind": "operator_run", "target": OBJ, "parameters": {
                "operator": "mesh.subdivide", "select_mode": "EDGE", "selector_domain": "FACE",
                "selector": {"normal": {"dir": [0, 0, 1]}}}},
            {"kind": "operator_run", "target": OBJ, "parameters": {
                "operator": "armature.subdivide", "out": {"new_edges": "$e"}}},
        ]
        for bad in bad_ops:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_operation(bad)


class TestWave2BPerClauseDiagnostics(unittest.TestCase):
    def setUp(self):
        self.obj = _cube_mesh_fixture()
        self.mesh = self.obj.data

    def test_all_of_reports_exact_failing_clause_and_empty_intersection(self):
        # Clause 0 matches 6 quad faces; clause 1 matches 0 (Z out of bounds)
        with self.assertRaises(RefusalError) as ctx:
            sel2.select_faces_v2(self.mesh, {
                "all_of": [
                    {"sides": {"op": "EQ", "n": 4}},
                    {"range": {"axis": "Z", "min": 5.0, "max": 10.0}},
                ],
            })
        msg = str(ctx.exception)
        self.assertIn("all_of[0] matched 6 faces", msg)
        self.assertIn("all_of[1] matched 0 faces", msg)
        self.assertIn("Z in [-1.000, 1.000]", msg)

        # Both clauses match > 0 individually, but intersection is empty
        with self.assertRaises(RefusalError) as ctx2:
            sel2.select_faces_v2(self.mesh, {
                "all_of": [
                    {"normal": {"dir": [0, 0, 1]}},
                    {"range": {"axis": "Z", "max": -0.5}},
                ],
            })
        msg2 = str(ctx2.exception)
        self.assertIn("all_of[0] matched 1 faces", msg2)
        self.assertIn("all_of[1] matched 1 faces", msg2)
        self.assertIn("intersection of all_of clauses was empty", msg2)

    def test_any_of_not_flag_and_result_set_diagnostics(self):
        with self.assertRaises(RefusalError) as ctx:
            sel2.select_faces_v2(self.mesh, {
                "any_of": [
                    {"range": {"axis": "X", "min": 9.0}},
                    {"sides": {"op": "EQ", "n": 5}},
                ],
            })
        msg = str(ctx.exception)
        self.assertIn("any_of[0] matched 0 faces", msg)
        self.assertIn("any_of[1] matched 0 faces", msg)
        self.assertIn("face side counts present: [4]", msg)

        with self.assertRaises(RefusalError) as ctx2:
            sel2.select_faces_v2(self.mesh, {"not": {"sides": {"op": "EQ", "n": 4}}})
        self.assertIn("not excluded 6/6 faces", str(ctx2.exception))

        with self.assertRaises(RefusalError) as ctx3:
            sel2.select_edges_v2(self.mesh, {"flag": "BOUNDARY", "result_set": "$rim"}, result_sets={"$rim": (4, 5)})
        self.assertIn("result_set '$rim' has 2 indices", str(ctx3.exception))
        self.assertIn("flag BOUNDARY on 0/12 edges", str(ctx3.exception))


class TestWave2BResultHandlesLifecycle(unittest.TestCase):
    def setUp(self):
        self.obj = _cube_mesh_fixture()
        self.ctx = _FakeContext(self.obj, step=0)

    def test_store_resolve_string_alias_and_loud_invalidation(self):
        # Step 1: inset bumps topology_step to 1 and records $panel & $rim
        self.ctx.topology_versions[self.obj] = 1
        summary = sh_rt.store_result_handles(
            self.ctx, self.obj, {"inner": "$panel", "rim": "$rim"},
            {"inner": ("FACE", [1]), "rim": ("FACE", [2, 3, 4, 5]), "new_faces": ("FACE", [2, 3, 4, 5])},
            topology_step=1,
        )
        self.assertEqual(summary["$panel"], {"domain": "FACE", "count": 1, "topology_step": 1})
        self.assertEqual(summary["$rim"], {"domain": "FACE", "count": 4, "topology_step": 1})

        # Immediate consumption at topology_step=1 succeeds
        rsets = sh_rt.resolve_selector_result_sets(self.ctx, self.obj, {"result_set": "$panel"}, "FACE")
        self.assertEqual(rsets, {"$panel": (1,)})
        matched = sel2.select_faces_v2(self.obj.data, {"result_set": "$panel"}, result_sets=rsets)
        self.assertEqual([f.index for f in matched], [1])

        # Non-topology edit (mesh_set_flow) keeps topology_step=1 -> $panel stays valid!
        flow_sum = sh_rt.capture_set_flow(self.ctx, self.obj, {"selected_edges": "$flowed"}, [4, 5, 6, 7])
        self.assertEqual(flow_sum["$flowed"], {"domain": "EDGE", "count": 4, "topology_step": 1})
        self.assertEqual(sh_rt.resolve_selector_result_sets(self.ctx, self.obj, {"result_set": "$panel"}, "FACE"), {"$panel": (1,)})

        # Subsequent topology edit bumps topology_step to 2 -> $panel and $rim MUST fail LOUDLY!
        self.ctx.topology_versions[self.obj] = 2
        for sel in ({"result_set": "$panel"}, {"all_of": [{"result_set": "$rim"}, {"sides": {"op": "EQ", "n": 4}}]}):
            with self.assertRaises(RefusalError) as err:
                sh_rt.resolve_selector_result_sets(self.ctx, self.obj, sel, "FACE")
            self.assertEqual(err.exception.code, "STALE_REVISION")
            self.assertIn("invalidated by a subsequent topology edit", str(err.exception))
            self.assertIn("recorded at topology_step=1, current=2", str(err.exception))

        # Single string alias binds $step2.new_faces/new_edges/new_verts AND semantic sub-keys
        alias_sum = sh_rt.store_result_handles(
            self.ctx, self.obj, "$step2",
            {"cap": ("FACE", [1]), "side": ("FACE", [2, 3]), "new_faces": ("FACE", [1, 2, 3]),
             "new_edges": ("EDGE", [4, 5]), "new_verts": ("VERT", [4, 5, 6, 7])},
            topology_step=2,
        )
        self.assertIn("$step2.new_faces", alias_sum)
        self.assertIn("$step2.cap", alias_sum)
        self.assertEqual(
            sh_rt.resolve_selector_result_sets(self.ctx, self.obj, {"result_set": "$step2.cap"}, "FACE"),
            {"$step2.cap": (1,)},
        )

    def test_missing_handle_domain_mismatch_and_extras_rehydration(self):
        self.ctx.topology_versions[self.obj] = 1
        sh_rt.store_result_handles(self.ctx, self.obj, {"inner": "$panel"}, {"inner": ("FACE", [1])}, 1)

        # Missing handle lists available handles
        with self.assertRaises(RefusalError) as err:
            sh_rt.resolve_selector_result_sets(self.ctx, self.obj, {"result_set": "$nope"}, "FACE")
        self.assertEqual(err.exception.code, "VALIDATION")
        self.assertIn("$panel", str(err.exception))

        # Domain mismatch (FACE handle used in EDGE selector)
        with self.assertRaises(RefusalError) as err2:
            sh_rt.resolve_selector_result_sets(self.ctx, self.obj, {"result_set": "$panel"}, "EDGE")
        self.assertEqual(err2.exception.code, "VALIDATION")
        self.assertIn("domain FACE", str(err2.exception))

        # Suspend/resume durability via context.extras
        resumed = _FakeContext(self.obj, step=1)
        resumed.extras = dict(self.ctx.extras)
        self.assertEqual(
            sh_rt.resolve_selector_result_sets(resumed, self.obj, {"result_set": "$panel"}, "FACE"),
            {"$panel": (1,)},
        )

    def test_operator_run_selection_domain_inference_and_capture(self):
        # Infer EDGE domain from flag/angle or operator name
        dom, idxs = sh_rt.prepare_operator_selection(
            self.ctx, self.obj, "mesh.mark_sharp", {"selector": {"flag": "SHARP"}}
        )
        self.assertEqual((dom, idxs), ("EDGE", [4, 5, 6, 7]))
        # Infer FACE domain from handle stored in context.result_sets
        sh_rt.store_result_handles(self.ctx, self.obj, {"inner": "$panel"}, {"inner": ("FACE", [1])}, 0)
        dom2, idxs2 = sh_rt.prepare_operator_selection(
            self.ctx, self.obj, "mesh.subdivide", {"selector": {"result_set": "$panel"}}
        )
        self.assertEqual((dom2, idxs2), ("FACE", [1]))
        # Snapshot & capture_operator_run reads selected faces/edges/verts
        snap = sh_rt.snapshot_mesh(self.obj.data)
        cap_sum = sh_rt.capture_operator_run(
            self.ctx, self.obj, {"selected_faces": "$sf", "selected_edges": "$se", "selected_verts": "$sv"}, snap
        )
        self.assertEqual(cap_sum["$sf"]["count"], 1)
        self.assertEqual(cap_sum["$se"]["count"], 4)
        self.assertEqual(cap_sum["$sv"]["count"], 4)

    def test_non_manifold_all_domains_and_attribute_domain_guard(self):
        # Closed cube has 0 non-manifold verts, edges, or faces.
        for dom in ("VERT", "EDGE", "FACE"):
            self.assertEqual(sel2.select_elements_v2(self.obj.data, dom, {"flag": "NON_MANIFOLD", "expect": {"exactly": 0}}), [])
        # Attribute domain check: FACE attr matches FACE, never VERT or EDGE; CORNER attr matches none.
        self.assertEqual([f.index for f in sel2.select_faces_v2(self.obj.data, {"attribute": {"name": "top_flag", "value": True}})], [1])
        self.assertEqual(sel2.select_vertices_v2(self.obj.data, {"attribute": {"name": "top_flag", "value": True}, "expect": {"exactly": 0}}), [])
        self.assertEqual(sel2.select_edges_v2(self.obj.data, {"attribute": {"name": "uv_corner", "value": 1}, "expect": {"exactly": 0}}), [])
        # Open quad plane (boundary edges have 1 face) + loose vert: all 4 edges, 5 verts, 1 face are NON_MANIFOLD.
        pvs = [SimpleNamespace(index=i, co=c, normal=(0, 0, 1)) for i, c in enumerate([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (5, 0, 0)])]
        pes = [SimpleNamespace(index=i, vertices=ab) for i, ab in enumerate([(0, 1), (1, 2), (2, 3), (3, 0)])]
        pfs = [SimpleNamespace(index=0, vertices=(0, 1, 2, 3), center=(0.5, 0.5, 0), normal=(0, 0, 1), area=1.0)]
        open_m = SimpleNamespace(vertices=pvs, edges=pes, polygons=pfs)
        self.assertEqual([e.index for e in sel2.select_edges_v2(open_m, {"flag": "NON_MANIFOLD"})], [0, 1, 2, 3])
        self.assertEqual([v.index for v in sel2.select_vertices_v2(open_m, {"flag": "NON_MANIFOLD"})], [0, 1, 2, 3, 4])
        self.assertEqual([f.index for f in sel2.select_faces_v2(open_m, {"flag": "NON_MANIFOLD"})], [0])
        # Bowtie / pinch vertex: two closed tetrahedra sharing ONLY vertex 0 -> every edge has 2 faces, ONLY vertex 0 is NON_MANIFOLD!
        bvs = [SimpleNamespace(index=i, co=(i, 0, 0), normal=(0, 0, 1)) for i in range(7)]
        b_faces_v = [(0, 1, 2), (0, 2, 3), (0, 3, 1), (1, 3, 2), (0, 4, 5), (0, 5, 6), (0, 6, 4), (4, 6, 5)]
        b_epairs = sorted({(min(vs[k], vs[(k + 1) % 3]), max(vs[k], vs[(k + 1) % 3])) for vs in b_faces_v for k in range(3)})
        bes = [SimpleNamespace(index=i, vertices=ab) for i, ab in enumerate(b_epairs)]
        bfs = [SimpleNamespace(index=i, vertices=vs, center=(0, 0, 0), normal=(0, 0, 1), area=1.0) for i, vs in enumerate(b_faces_v)]
        bowtie = SimpleNamespace(vertices=bvs, edges=bes, polygons=bfs)
        self.assertEqual(sel2.select_edges_v2(bowtie, {"flag": "NON_MANIFOLD", "expect": {"exactly": 0}}), [])
        self.assertEqual(sel2.select_faces_v2(bowtie, {"flag": "NON_MANIFOLD", "expect": {"exactly": 0}}), [])
        self.assertEqual([v.index for v in sel2.select_vertices_v2(bowtie, {"flag": "NON_MANIFOLD"})], [0])

    def test_renamed_object_isolation_count_bounds_stale_and_deform_provenance(self):
        # 1. Renamed object keeps its handles; a new object taking its old name MUST NOT inherit them!
        self.ctx.topology_versions[self.obj] = 1
        sh_rt.store_result_handles(self.ctx, self.obj, {"inner": "$panel"}, {"inner": ("FACE", [1])}, 1)
        self.obj.name = "CubeOld"
        other = _FakeObj("Cube", "MESH", 202, _cube_mesh_fixture().data, None)
        resumed = _FakeContext(self.obj, step=1)
        resumed.topology_versions[other] = 1
        resumed.extras = dict(self.ctx.extras)
        self.assertEqual(sh_rt.resolve_selector_result_sets(resumed, self.obj, {"result_set": "$panel"}, "FACE"), {"$panel": (1,)})
        with self.assertRaises(RefusalError) as err_iso:
            sh_rt.resolve_selector_result_sets(resumed, other, {"result_set": "$panel"}, "FACE")
        self.assertEqual(err_iso.exception.code, "VALIDATION")
        # 2. Count change without bumping topology_step OR out-of-range index raises STALE_REVISION!
        self.obj.data.polygons.pop()
        with self.assertRaises(RefusalError) as err_cnt:
            sh_rt.resolve_selector_result_sets(self.ctx, self.obj, {"result_set": "$panel"}, "FACE")
        self.assertEqual(err_cnt.exception.code, "STALE_REVISION")
        self.ctx.result_sets[(sh_rt.obj_key(other), "$oob")] = {"domain": "FACE", "indices": (99,), "topology_step": 1}
        with self.assertRaises(RefusalError) as err_oob:
            sh_rt.resolve_selector_result_sets(self.ctx, other, {"result_set": "$oob"}, "FACE")
        self.assertEqual(err_oob.exception.code, "STALE_REVISION")
        # 3. Pure deform (all vertices moved, topology unchanged) MUST report empty new_verts/new_edges/new_faces!
        deform_obj = _cube_mesh_fixture()
        deform_ctx = _FakeContext(deform_obj, step=0)
        snap = sh_rt.snapshot_mesh(deform_obj.data)
        for v in deform_obj.data.vertices: v.co = (v.co[0] * 1.2 + 0.5, v.co[1] * 1.2, v.co[2] + 2.0)
        cap = sh_rt.capture_operator_run(deform_ctx, deform_obj, {"new_verts": "$nv", "new_edges": "$ne", "new_faces": "$nf"}, snap)
        self.assertEqual((cap["$nv"]["count"], cap["$ne"]["count"], cap["$nf"]["count"]), (0, 0, 0))
        # 4. Provenance attributes tag pre-existing=1, detect newly added=0 (ignoring moved existing verts), and clean up!
        class _FakeAttrs(dict):
            active_index = 0
            def new(self, name, dtype, domain):
                n = {"POINT": len(deform_obj.data.vertices), "EDGE": len(deform_obj.data.edges), "FACE": len(deform_obj.data.polygons)}[domain]
                a = SimpleNamespace(name=name, data_type=dtype, domain=domain, data=[SimpleNamespace(value=0) for _ in range(n)])
                self[name] = a; self.active_index = len(self) - 1; return a
            def remove(self, attr): self.pop(attr.name, None)
        deform_obj.data.attributes = _FakeAttrs(sharp_edge=deform_obj.data.attributes["sharp_edge"])
        snap2 = sh_rt.snapshot_mesh(deform_obj.data)
        tok = sh_rt.tag_mesh_provenance(deform_obj.data)
        self.assertEqual([d.value for d in deform_obj.data.attributes["__angelo_prov_v"].data], [1] * 8)
        deform_obj.data.vertices[0].co = (9.0, 9.0, 9.0)  # Moved pre-existing vert (prov=1)
        deform_obj.data.vertices.append(SimpleNamespace(index=8, co=(3.0, 3.0, 3.0), normal=(0, 0, 1), select=True))
        deform_obj.data.attributes["__angelo_prov_v"].data.append(SimpleNamespace(value=0))
        nv, ne, nf = sh_rt.collect_mesh_provenance_diff(deform_obj.data, snap2)
        self.assertEqual((nv, ne, nf), ([8], [], []))
        sh_rt.clear_mesh_provenance(deform_obj.data, tok)
        self.assertNotIn("__angelo_prov_v", deform_obj.data.attributes)
        self.assertEqual(deform_obj.data.attributes.active_index, 0)


if __name__ == "__main__":
    unittest.main()
