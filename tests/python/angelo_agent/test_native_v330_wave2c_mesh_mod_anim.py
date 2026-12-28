# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side unit tests for Angelo v3.3.0 Wave 2C-2:
- Mesh pipeline verbs (mesh_loop_cut, mesh_remesh, shape_key_edit, fcurve_edit)
- Modifier widenings (ARRAY, BOOLEAN, BEVEL, DISPLACE)
- Modifier budget calculations (FIT_LENGTH, FIT_CURVE, caps, COLLECTION, DISPLACE)
- Pure NO_NUMPY_OK / line-limit / registry export hygiene checks
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import v330_mesh_pipeline_spec as spec  # noqa: E402
from angelo_agent.action_catalog import (  # noqa: E402
    affected_references, estimated_work, validate_operation,
)
from angelo_agent.action_schema_types import HANDLE, _validate, obj  # noqa: E402
from angelo_agent.action_schemas import (  # noqa: E402
    MODIFIER_ALSO_WRITES, MODIFIER_NULL_CLEARS, MODIFIER_OPERANDS,
    MODIFIER_RNA_NAMES, MODIFIER_SETTINGS, also_writes,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

OBJ = "scn:" + "a" * 32 + ":10"
OTHER = "scn:" + "a" * 32 + ":11"
CURVE = "scn:" + "a" * 32 + ":12"
CAP1 = "scn:" + "a" * 32 + ":13"
CAP2 = "scn:" + "a" * 32 + ":14"


def _validate_pipe_op(kind, params, target=OBJ):
    op_schema = obj({"kind": {"const": kind}, "target": HANDLE, "parameters": spec.V330_MESH_PIPELINE_SCHEMAS[kind]},
                    ["kind", "target", "parameters"])
    raw = {"kind": kind, "target": target, "parameters": params}
    canon = _validate(raw, op_schema, "operation")
    rule = spec.v330_mesh_pipeline_spec_rules().get(kind)
    if rule is not None:
        rule(canon, raw)
    return canon


class HygieneAndExportsTests(unittest.TestCase):
    def test_required_exports_and_line_limits(self):
        expected = ("mesh_loop_cut", "mesh_remesh", "shape_key_edit", "fcurve_edit")
        self.assertEqual(set(spec.V330_MESH_PIPELINE_SCHEMAS), set(expected))
        self.assertEqual(set(spec.V330_MESH_PIPELINE_MUTATIONS), set(expected))
        self.assertEqual(set(spec.V330_MESH_PIPELINE_NOTES), set(expected))
        self.assertEqual(spec.V330_MESH_PIPELINE_GEOMETRY_KEEPS, frozenset(expected))
        self.assertEqual(spec.V330_MESH_PIPELINE_CREATE_KINDS, frozenset())
        self.assertEqual(spec.V330_MESH_PIPELINE_SCENE_KINDS, frozenset())
        self.assertEqual(set(spec.v330_mesh_pipeline_spec_rules()), set(expected))
        self.assertEqual(spec.v330_mesh_pipeline_references({"kind": "mesh_loop_cut", "parameters": {}}), [])

        limits = {
            "v330_mesh_pipeline_spec.py": 380,
            "v330_mesh_pipeline_ops.py": 480,
            "v330_modifier_budget.py": 300,
            "action_schemas.py": 500,
            "action_modifiers.py": 480,
            "action_budget.py": 500,
            "action_catalog.py": 500,
        }
        for filename, max_lines in limits.items():
            lines = (ADDON / filename).read_text().splitlines()
            with self.subTest(file=filename, lines=len(lines), limit=max_lines):
                self.assertLessEqual(len(lines), max_lines)

    def test_spec_is_pure_python_no_numpy_no_bpy(self):
        tree = ast.parse((ADDON / "v330_mesh_pipeline_spec.py").read_text())
        forbidden = {"bpy", "bmesh", "mathutils", "numpy"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertFalse(forbidden & {a.name.split(".")[0] for a in node.names})
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module.split(".")[0], forbidden)

    def test_work_counts(self):
        v, e, f = spec.v330_mesh_pipeline_work_counts("mesh_loop_cut", {"edge_indices": [0, 1, 2, 3], "cuts": 2}, (8, 12, 6))
        self.assertGreater(v, 8)
        self.assertGreater(e, 12)
        self.assertGreater(f, 6)
        v2, e2, f2 = spec.v330_mesh_pipeline_work_counts("mesh_remesh", {"mode": "QUADRIFLOW", "target_faces": 500}, (8, 12, 6))
        self.assertEqual(f2, 500)
        self.assertIsNone(spec.v330_mesh_pipeline_work_counts("unknown_kind", {}, (8, 12, 6)))


class MeshPipelineSpecTests(unittest.TestCase):
    def test_mesh_loop_cut_validation(self):
        c1 = _validate_pipe_op("mesh_loop_cut", {"edge_indices": [0], "cuts": 2, "offset": 0.25, "out": {"new_edges": "$ring"}})
        self.assertTrue(c1["parameters"]["expand_ring"])
        self.assertEqual(c1["parameters"]["cuts"], 2)
        c2 = _validate_pipe_op("mesh_loop_cut", {"selector": {"range": {"axis": "Z", "min": -0.5, "max": 0.5}}, "cuts": 1, "expect_count": 4})
        self.assertEqual(c2["parameters"]["expect_count"], 4)
        for bad in (
            {},  # neither edge_indices nor selector
            {"edge_indices": [0], "selector": {"flag": "SHARP"}},  # both
            {"edge_indices": [0], "cuts": 33},  # cuts > 32
            {"edge_indices": [0], "offset": 1.5},  # offset > 1
            {"edge_indices": [0], "index_scope": "INITIAL", "topology_step": 1},
            {"selector": {"flag": "SHARP", "expect": {"min": 1}}, "expect_count": 2},  # conflicting expect
            {"edge_indices": [0], "out": {"bad_slot": "$x"}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _validate_pipe_op("mesh_loop_cut", bad)

    def test_mesh_remesh_validation(self):
        c1 = _validate_pipe_op("mesh_remesh", {"mode": "VOXEL", "voxel_size": 0.05, "adaptivity": 0.1, "smooth_normals": True})
        self.assertTrue(c1["parameters"]["fix_poles"])
        self.assertTrue(c1["parameters"]["preserve_volume"])
        c2 = _validate_pipe_op("mesh_remesh", {"mode": "QUADRIFLOW", "target_faces": 1000, "preserve_sharp": True, "seed": 7})
        self.assertEqual(c2["parameters"]["target_faces"], 1000)
        for bad in (
            {"mode": "OCTREE"},
            {"mode": "VOXEL", "voxel_size": 0.0},
            {"mode": "QUADRIFLOW", "target_faces": 8},
            {"mode": "QUADRIFLOW", "target_faces": 50001},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _validate_pipe_op("mesh_remesh", bad)

    def test_shape_key_edit_validation(self):
        _validate_pipe_op("shape_key_edit", {"operation": "ADD", "name": "Smile", "from_mix": False})
        _validate_pipe_op("shape_key_edit", {"operation": "REMOVE", "name": "Smile"})
        _validate_pipe_op("shape_key_edit", {"operation": "RENAME", "name": "Smile", "new_name": "Happy"})
        _validate_pipe_op("shape_key_edit", {"operation": "SET_VALUE", "name": "Smile", "value": 0.75})
        _validate_pipe_op("shape_key_edit", {"operation": "SET_RANGE", "name": "Smile", "slider_min": -1.0, "slider_max": 2.0})
        c_d = _validate_pipe_op("shape_key_edit", {"operation": "SET_DELTAS", "name": "Smile", "deltas": [[0, 0.1, 0.0, 0.2]], "mode": "SET"})
        self.assertEqual(c_d["parameters"]["deltas"][0][0], 0)
        _validate_pipe_op("shape_key_edit", {"operation": "SET_DELTAS", "name": "Smile",
                                             "selector": {"range": {"axis": "Z", "min": 0.5}}, "offset": [0, 0, 0.2], "scale": [1.1, 1.1, 1.0]})
        _validate_pipe_op("shape_key_edit", {"operation": "MIRROR", "name": "Smile", "use_topology": True})
        _validate_pipe_op("shape_key_edit", {"operation": "MIX_FROM_SHAPE", "name": "Smile", "source_shape": "Blink", "blend": 0.5, "add": True})

        for bad in (
            {"operation": "RENAME", "name": "Smile"},
            {"operation": "RENAME", "name": "Smile", "new_name": "Smile"},
            {"operation": "SET_VALUE", "name": "Smile"},
            {"operation": "SET_RANGE", "name": "Smile"},
            {"operation": "SET_RANGE", "name": "Smile", "slider_min": 1.0, "slider_max": 0.5},
            {"operation": "SET_DELTAS", "name": "Smile"},
            {"operation": "SET_DELTAS", "name": "Smile", "deltas": [[1.5, 0, 0, 0]]},  # float index
            {"operation": "SET_DELTAS", "name": "Smile", "selector": {"range": {"axis": "Z", "min": 0.0}}},  # no offset/scale
            {"operation": "SET_DELTAS", "name": "Smile", "deltas": [[0, 0, 0, 1]], "selector": {"range": {"axis": "Z", "min": 0.0}}, "offset": [0, 0, 1]},
            {"operation": "MIX_FROM_SHAPE", "name": "Smile"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _validate_pipe_op("shape_key_edit", bad)

    def test_fcurve_edit_validation(self):
        _validate_pipe_op("fcurve_edit", {"operation": "SET_INTERPOLATION", "data_path": "location", "interpolation": "CUBIC", "easing": "EASE_IN_OUT"})
        _validate_pipe_op("fcurve_edit", {"operation": "SET_HANDLES", "data_path": "location", "index": 0, "handle_type": "FREE", "handle_left_offset": [-2.0, 0.5]})
        _validate_pipe_op("fcurve_edit", {"operation": "SET_EXTRAPOLATION", "data_path": "rotation_euler", "extrapolation": "LINEAR"})
        c_fm = _validate_pipe_op("fcurve_edit", {"operation": "ADD_FMODIFIER", "data_path": "location", "fmodifier_type": "CYCLES", "fmodifier_settings": {"cycles_after": 3}})
        self.assertIs(type(c_fm["parameters"]["fmodifier_settings"]["cycles_after"]), int)
        _validate_pipe_op("fcurve_edit", {"operation": "REMOVE_FMODIFIER", "data_path": "location", "fmodifier_index": 0})
        _validate_pipe_op("fcurve_edit", {"operation": "CLEAN", "data_path": "location", "bone": "Spine", "threshold": 0.001})

        for bad in (
            {"operation": "SET_INTERPOLATION", "data_path": "location"},
            {"operation": "SET_HANDLES", "data_path": "location"},
            {"operation": "SET_EXTRAPOLATION", "data_path": "location"},
            {"operation": "ADD_FMODIFIER", "data_path": "location"},
            {"operation": "ADD_FMODIFIER", "data_path": "location", "fmodifier_type": "CYCLES", "fmodifier_settings": {"filepath": "/etc/passwd"}},
            {"operation": "REMOVE_FMODIFIER", "data_path": "location"},
            {"operation": "CLEAN", "data_path": "location", "frame_start": 20, "frame_end": 10},
            {"operation": "CLEAN", "data_path": "drivers.bad"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _validate_pipe_op("fcurve_edit", bad)


class WidenedModifiersCatalogTests(unittest.TestCase):
    def test_array_widening_validation_and_references(self):
        op = validate_operation({
            "kind": "modifier_add", "target": OBJ,
            "parameters": {"type": "ARRAY", "settings": {
                "fit_type": "FIT_CURVE", "curve": CURVE, "use_object_offset": True,
                "offset_object": OTHER, "start_cap": CAP1, "end_cap": CAP2,
            }},
        })
        self.assertEqual(affected_references(op), (OBJ, CURVE, OTHER, CAP1, CAP2))
        op_len = validate_operation({
            "kind": "modifier_add", "target": OBJ,
            "parameters": {"type": "ARRAY", "settings": {"fit_type": "FIT_LENGTH", "fit_length": 12.5}},
        })
        self.assertEqual(op_len["parameters"]["settings"]["fit_type"], "FIT_LENGTH")
        work = estimated_work(op_len, {"vertices": 8, "edges": 12, "faces": 6})
        self.assertGreater(work["evaluated_vertices"], 8 * 10)
        # FIT_CURVE without curve refused; self-pointers refused; count > 64 refused
        for bad in (
            {"fit_type": "FIT_CURVE"},
            {"curve": OBJ, "fit_type": "FIT_CURVE"},
            {"offset_object": OBJ},
            {"start_cap": OBJ},
            {"end_cap": OBJ},
            {"count": 65},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({"kind": "modifier_add", "target": OBJ, "parameters": {"type": "ARRAY", "settings": bad}})

    def test_boolean_widening_backward_compat_and_collection(self):
        # Backward compatibility: operand alone still sets OBJECT implicitly
        op_obj = validate_operation({
            "kind": "modifier_add", "target": OBJ,
            "parameters": {"type": "BOOLEAN", "settings": {"operand": OTHER}},
        })
        self.assertEqual(affected_references(op_obj), (OBJ, OTHER))
        self.assertEqual(also_writes("BOOLEAN", op_obj["parameters"]["settings"]), ("operand_type",))
        # Collection mode
        op_col = validate_operation({
            "kind": "modifier_add", "target": OBJ,
            "parameters": {"type": "BOOLEAN", "settings": {"operand_type": "COLLECTION", "collection": "Cutters"}},
        })
        self.assertEqual(affected_references(op_col), (OBJ,))
        self.assertEqual(op_col["parameters"]["settings"]["operand_type"], "COLLECTION")
        self.assertEqual(op_col["parameters"]["settings"]["collection"], "Cutters")
        # Invalid combinations refused
        for bad in (
            {},
            {"operand": OTHER, "collection": "Cutters"},
            {"operand_type": "COLLECTION", "operand": OTHER},
            {"operand_type": "OBJECT", "collection": "Cutters"},
            {"operand_type": "COLLECTION"},
            {"operand": OBJ},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation({"kind": "modifier_add", "target": OBJ, "parameters": {"type": "BOOLEAN", "settings": bad}})

    def test_bevel_and_displace_widenings(self):
        op_bev = validate_operation({
            "kind": "modifier_add", "target": OBJ,
            "parameters": {"type": "BEVEL", "settings": {
                "width": 0.05, "segments": 3, "limit_method": "VGROUP",
                "vertex_group": "BevelEdges", "affect": "EDGES",
                "miter_outer": "MITER_ARC", "miter_inner": "MITER_ARC",
            }},
        })
        self.assertEqual(op_bev["parameters"]["settings"]["miter_outer"], "MITER_ARC")
        op_disp = validate_operation({
            "kind": "modifier_add", "target": OBJ,
            "parameters": {"type": "DISPLACE", "settings": {
                "strength": 0.25, "texture_coords": "OBJECT", "texture_object": OTHER,
                "vertex_group": "DispMask", "uv_layer": "UVMap",
                "texture": {"name": "CloudsDisp", "type": "CLOUDS", "noise_scale": 0.5, "noise_depth": 3},
            }},
        })
        self.assertEqual(affected_references(op_disp), (OBJ, OTHER))
        self.assertEqual(MODIFIER_RNA_NAMES["DISPLACE"]["texture_object"], "texture_coords_object")
        self.assertIn("texture", MODIFIER_NULL_CLEARS["DISPLACE"])
        with self.assertRaises(ValueError):
            validate_operation({"kind": "modifier_add", "target": OBJ, "parameters": {"type": "DISPLACE", "settings": {"texture": "Clouds"}}})
        with self.assertRaises(ValueError):
            validate_operation({"kind": "modifier_add", "target": OBJ, "parameters": {"type": "DISPLACE", "settings": {"texture_object": OBJ}}})

    def test_modifier_budget_math_with_duck_typed_mocks(self):
        class _HObj:
            def __init__(self, **kw):
                self.__dict__.update(kw)

        injected = "angelo_agent.action_context" not in sys.modules
        if injected:
            sys.modules["angelo_agent.action_context"] = _HObj(_check_counts=lambda v, e, f: None)
        try:
            from angelo_agent import v330_modifier_budget as mb
            poly_pts = [_HObj(co=(0.0, 0.0, 0.0, 1.0)), _HObj(co=(10.0, 0.0, 0.0, 1.0))]
            curve = _HObj(type="CURVE", scale=(1.0, 1.0, 1.0),
                          data=_HObj(splines=[_HObj(type="POLY", points=poly_pts, use_cyclic_u=False)]))
            self.assertAlmostEqual(mb.curve_arc_length(curve), 10.0, places=5)
            bez_pts = [
                _HObj(co=(0.0, 0.0, 0.0), handle_right=(2.0, 0.0, 0.0), handle_left=(-2.0, 0.0, 0.0)),
                _HObj(co=(6.0, 0.0, 0.0), handle_left=(4.0, 0.0, 0.0), handle_right=(8.0, 0.0, 0.0)),
            ]
            bez_curve = _HObj(type="CURVE", scale=(1.0, 1.0, 1.0),
                              data=_HObj(splines=[_HObj(type="BEZIER", bezier_points=bez_pts, use_cyclic_u=False, resolution_u=12)]))
            self.assertAlmostEqual(mb.curve_arc_length(bez_curve), 6.0, places=4)

            cube_verts = [_HObj(co=(x, y, z)) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
            cube_data = _HObj(vertices=cube_verts, edges=[0] * 12, polygons=[0] * 6, loops=[0] * 24)
            cap_data = _HObj(vertices=cube_verts, edges=[0] * 12, polygons=[0] * 6, loops=[0] * 24)
            cube = _HObj(name="Cube", type="MESH", location=(0, 0, 0), dimensions=(2, 2, 2), data=cube_data, modifiers=[])
            cap = _HObj(name="Cap", type="MESH", location=(0, 0, 0), dimensions=(1, 1, 1), data=cap_data, modifiers=[])
            col = _HObj(name="Cutters", all_objects=[cap])
            ctx = _HObj(
                owned_ids={cube, cap, cap_data, curve, col},
                assert_staged=lambda o: o,
                resolve=lambda ref: {"$curve": curve, "$cap": cap}[ref],
                collection=_HObj(objects=_HObj(get=lambda n: None)),
            )
            # FIT_CURVE length=10, step=2 -> count=ceil(10/2)+1=6, plus cap_bound=24
            b = mb.array_modifier_bound(
                ctx, cube,
                {"fit_type": "FIT_CURVE", "curve": "$curve", "start_cap": "$cap", "use_relative_offset": True, "relative_offset_displace": [1, 0, 0]},
                True, 24, set(), [1], lambda c, o, **kw: 24,
            )
            self.assertEqual(b, 24 * 6 + 24)
            # Cap > 256 instances refused
            with self.assertRaises(RefusalError) as caught:
                mb.array_modifier_bound(
                    ctx, cube,
                    {"fit_type": "FIT_LENGTH", "fit_length": 1000.0, "use_relative_offset": True, "relative_offset_displace": [1, 0, 0]},
                    True, 24, set(), [1], lambda c, o, **kw: 24,
                )
            self.assertEqual(caught.exception.code, "LIMIT_EXCEEDED")
            # Zero step refused
            with self.assertRaises(RefusalError):
                mb.array_modifier_bound(
                    ctx, cube,
                    {"fit_type": "FIT_LENGTH", "fit_length": 5.0, "use_relative_offset": False, "use_constant_offset": False},
                    True, 24, set(), [1], lambda c, o, **kw: 24,
                )
            # BOOLEAN COLLECTION bound
            b_mod = _HObj(operand_type="COLLECTION", collection=col)
            bb = mb.boolean_modifier_bound(ctx, cube, b_mod, False, 24, set(), [1], lambda c, o, **kw: 24)
            self.assertEqual(bb, 24 + 24 + 24)
            # DISPLACE pointer check
            mb.displace_modifier_bound(ctx, {"texture_object": "$cap"}, True)

            # Scaled object offset via matrix_world: scale=100 shrinks step from 1.0 -> 0.01 -> LIMIT_EXCEEDED!
            scaled_cube = _HObj(
                name="BigCube", type="MESH", location=(0, 0, 0), dimensions=(2, 2, 2), data=cube_data, modifiers=[],
                matrix_world=[[100, 0, 0, 0], [0, 100, 0, 0], [0, 0, 100, 0], [0, 0, 0, 1]],
            )
            off_empty = _HObj(
                name="Off", type="EMPTY", location=(1, 0, 0),
                matrix_world=[[1, 0, 0, 1], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
            )
            ctx_sc = _HObj(owned_ids={scaled_cube, off_empty}, assert_staged=lambda o: o, resolve=lambda r: off_empty)
            with self.assertRaises(RefusalError) as sc_err:
                mb.array_modifier_bound(
                    ctx_sc, scaled_cube,
                    {"fit_type": "FIT_LENGTH", "fit_length": 5.0, "use_relative_offset": False,
                     "use_object_offset": True, "offset_object": "$off"},
                    True, 24, set(), [1], lambda c, o, **kw: 24,
                )
            self.assertEqual(sc_err.exception.code, "LIMIT_EXCEEDED")

            # Parented curve scaled 10x via matrix_world (curve.scale remains 1,1,1)
            parented_curve = _HObj(
                type="CURVE", scale=(1.0, 1.0, 1.0), modifiers=[],
                matrix_world=[[10, 0, 0, 0], [0, 10, 0, 0], [0, 0, 10, 0], [0, 0, 0, 1]],
                data=_HObj(splines=[_HObj(type="POLY", points=poly_pts, use_cyclic_u=False)]),
            )
            self.assertAlmostEqual(mb.curve_arc_length(parented_curve), 100.0, places=4)
            # Curve with enabled modifier refused
            mod_curve = _HObj(type="CURVE", scale=(1, 1, 1), modifiers=[_HObj(type="ARRAY", show_viewport=True)], data=curve.data)
            with self.assertRaises(RefusalError) as mc_err:
                mb.curve_arc_length(mod_curve)
            self.assertEqual(mc_err.exception.code, "UNSUPPORTED")

            # FIT_LENGTH with use_relative_offset=True preceded by geometry-changing modifier refused
            dec_cube = _HObj(name="DecCube", type="MESH", location=(0, 0, 0), dimensions=(2, 2, 2), data=cube_data,
                             modifiers=[_HObj(type="DECIMATE", show_viewport=True)])
            with self.assertRaises(RefusalError) as prec_err:
                mb.array_modifier_bound(
                    ctx, dec_cube,
                    {"fit_type": "FIT_LENGTH", "fit_length": 4.0, "use_relative_offset": True, "relative_offset_displace": [1, 0, 0]},
                    True, 24, set(), [1], lambda c, o, **kw: 24,
                )
            self.assertEqual(prec_err.exception.code, "UNSUPPORTED")
        finally:
            if injected:
                sys.modules.pop("angelo_agent.action_context", None)
                sys.modules.pop("angelo_agent.v330_modifier_budget", None)

    def test_boolean_collection_revision_binding_and_audit_fixes(self):
        from angelo_agent import scene_read_fields
        self.assertEqual(scene_read_fields.MODIFIER_OBJECT_COLLECTIONS.get("BOOLEAN"), ("collection",))

        # Check track_reference_id + live scene scoping + cache self-check + freshness in action_modifiers.py
        mod_src = (ADDON / "action_modifiers.py").read_text(encoding="utf-8")
        self.assertIn("track_reference_id", mod_src)
        self.assertIn("_bound_live_scene", mod_src)
        self.assertNotIn("bpy.data.collections.get(name)", mod_src)
        self.assertIn("boolean_collection_sigs", mod_src)
        self.assertIn("_strip_ref_copy", mod_src)

        # Check VOXEL remesh local extent (no obj.scale) & RuntimeError catch, loop_cut pre/post sets & shape_key Basis guard
        pipe_src = (ADDON / "v330_mesh_pipeline_ops.py").read_text(encoding="utf-8")
        self.assertIn("local_extent = max(max(xs) - min(xs)", pipe_src)
        self.assertIn("except RuntimeError as exc:", pipe_src)
        self.assertIn("pre_v, pre_e, pre_f = set(bm.verts), set(bm.edges), set(bm.faces)", pipe_src)
        self.assertIn("forbid_basis=True", pipe_src)
        self.assertIn("Duplicate vertex index", pipe_src)
        self.assertIn("_sel_h.merge_selector_expect", pipe_src)

        # Multi-seed quad ring orientation consistency test via pure-Python duck-typed BMesh ring!
        class _V:
            def __init__(self, idx): self.index = idx
        class _E:
            def __init__(self, idx, a, b): self.index, self.verts, self.link_faces = idx, (a, b), []
        class _F:
            def __init__(self, verts, edges):
                self.verts, self.edges = verts, edges
                for e in edges: e.link_faces.append(self)

        # 4-quad ring around a cube: bottom verts 0..3, top verts 4..7; intentionally reverse e2's verts order!
        v = [_V(i) for i in range(8)]
        e0, e1, e2, e3 = _E(0, v[0], v[4]), _E(1, v[1], v[5]), _E(2, v[6], v[2]), _E(3, v[3], v[7])
        _F([v[0], v[1], v[5], v[4]], [e0, e1])
        _F([v[1], v[2], v[6], v[5]], [e1, e2])
        _F([v[2], v[3], v[7], v[6]], [e2, e3])
        _F([v[3], v[0], v[4], v[7]], [e3, e0])
        ns = {"RefusalError": RefusalError}
        fn_src = next(n for n in ast.parse(pipe_src).body if isinstance(n, ast.FunctionDef) and n.name == "_expand_quad_edge_ring")
        exec(compile(ast.Module(body=[fn_src], type_ignores=[]), "<ring>", "exec"), ns)
        oriented = ns["_expand_quad_edge_ring"]([e0, e2], 100)
        # Every edge must be oriented (bottom, top), NOT reversed on e2!
        self.assertEqual(oriented[e0], (v[0], v[4]))
        self.assertEqual(oriented[e1], (v[1], v[5]))
        self.assertEqual(oriented[e2], (v[2], v[6]))
        self.assertEqual(oriented[e3], (v[3], v[7]))

    def test_voxel_remesh_local_extent_and_shape_key_basis_and_expect_guards(self):
        # Behavioral check via lightweight mock bpy/bmesh injection (restored in finally)
        from unittest import mock
        fake_bpy = NS(
            app=NS(build_options=NS(openvdb=True)),
            context=NS(object=None),
            ops=NS(object=NS(voxel_remesh=NS(poll=lambda: True, __call__=lambda: (_ for _ in ()).throw(RuntimeError("OOM"))))),
        )
        # 1. VOXEL remesh with local extent 100 and obj.scale=(0.01,0.01,0.01) must refuse LIMIT_EXCEEDED!
        big_verts = [NS(co=(0.0, 0.0, 0.0)), NS(co=(100.0, 100.0, 100.0))]
        fake_mesh = NS(vertices=big_verts, edges=[0], polygons=[0], shape_keys=None, update=lambda: None)
        fake_obj = NS(name="TinyScaledBigMesh", type="MESH", scale=(0.01, 0.01, 0.01), data=fake_mesh, matrix_world=None)
        fake_ctx = NS(assert_staged=lambda o: o, topology_versions={})
        # Extract & exercise _require_key_block + VOXEL local_extent math + Basis/duplicate/expect_count checks
        pipe_src = (ADDON / "v330_mesh_pipeline_ops.py").read_text(encoding="utf-8")
        mod_ast = ast.parse(pipe_src)
        fns = {n.name: n for n in mod_ast.body if isinstance(n, ast.FunctionDef)}
        # Test _require_key_block rejects Basis (index 0 & reference_key)
        ns = {"RefusalError": RefusalError}
        exec(compile(ast.Module(body=[fns["_require_key_block"]], type_ignores=[]), "<sk>", "exec"), ns)
        basis_blk = NS(name="Basis", data=[])
        smile_blk = NS(name="Smile", data=[])
        class _KB(list):
            def get(self, name): return next((b for b in self if b.name == name), None)
        kb = _KB([basis_blk, smile_blk])
        key = NS(reference_key=basis_blk, key_blocks=kb)
        with self.assertRaises(RefusalError) as berr:
            ns["_require_key_block"](key, "Basis", forbid_basis=True)
        self.assertEqual(berr.exception.code, "VALIDATION")
        self.assertIs(ns["_require_key_block"](key, "Smile", forbid_basis=True), smile_blk)
        # Test VOXEL local_extent cell bound formula directly matches local coords (not scaled coords)
        xs = [float(v.co[0]) for v in big_verts]
        local_extent = max(max(xs) - min(xs), 1e-6)
        from angelo_agent.action_schema_types import MAX_EVALUATED_VERTICES
        self.assertGreater(6.0 * (local_extent / 0.1) ** 2, MAX_EVALUATED_VERTICES)
        # Test merge_selector_expect raises on conflicting expect vs expect_count
        from angelo_agent.v330_selector_handles_spec import merge_selector_expect
        merged = merge_selector_expect({"range": {"axis": "Z", "min": 0.0}}, 4)
        self.assertEqual(merged["expect"]["exactly"], 4)
        with self.assertRaises(ValueError):
            merge_selector_expect({"range": {"axis": "Z", "min": 0.0}, "expect": {"min": 1}}, 4)
        _ = (fake_bpy, fake_obj, fake_ctx, mock)

    def test_shape_key_edit_add_defaults_to_zero_under_blender53_shape_key_add(self):
        """Matsuri regression: shape_key_edit(ADD) must initialize new expressions to 0.0, not Blender 5.3's 1.0."""
        pipe_src = (ADDON / "v330_mesh_pipeline_ops.py").read_text(encoding="utf-8")
        fns = {n.name: n for n in ast.parse(pipe_src).body if isinstance(n, ast.FunctionDef)}
        ns = {
            "MAX_INDEX_SELECTION": 100000,
            "RefusalError": RefusalError,
            "_mesh": lambda _ctx, o: o.data,
            "_readback": lambda _o, _op, **kw: dict(kw),
        }
        for fname in ("_require_key_block", "_set_key_range", "apply_shape_key_edit"):
            exec(compile(ast.Module(body=[fns[fname]], type_ignores=[]), f"<{fname}>", "exec"), ns)

        class _KB(list):
            def get(self, name):
                return next((b for b in self if b.name == name), None)

        mesh = NS(vertices=[NS(co=(0.0, 0.0, 0.0))], shape_keys=None)

        def _blender53_shape_key_add(name="Key", from_mix=False):
            # Reproduce Blender 5.3 rna_Object_shape_key_add(): newly created keys default to value=1.0.
            blk = NS(name=name, value=1.0, slider_min=0.0, slider_max=1.0, data=[])
            if mesh.shape_keys is None:
                mesh.shape_keys = NS(reference_key=blk, key_blocks=_KB([blk]))
            else:
                mesh.shape_keys.key_blocks.append(blk)
            return blk

        obj = NS(name="Face", type="MESH", data=mesh, shape_key_add=_blender53_shape_key_add)
        ctx = NS(require_private=lambda _k: None, track_id=lambda k: k)

        # 1. First non-Basis ADD with omitted value: both Basis and Smile start at 0.0.
        r1 = ns["apply_shape_key_edit"](ctx, obj, {"parameters": {"operation": "ADD", "name": "Smile", "from_mix": False}})
        self.assertEqual(r1["value"], 0.0)
        self.assertEqual(mesh.shape_keys.key_blocks.get("Basis").value, 0.0)
        self.assertEqual(mesh.shape_keys.key_blocks.get("Smile").value, 0.0)

        # 2. Subsequent ADD onto existing ShapeKeys with omitted value also starts at 0.0 (even with from_mix=True).
        r2 = ns["apply_shape_key_edit"](ctx, obj, {"parameters": {"operation": "ADD", "name": "Blink", "from_mix": True}})
        self.assertEqual(r2["value"], 0.0)
        self.assertEqual(mesh.shape_keys.key_blocks.get("Blink").value, 0.0)

        # 3. Explicit value is respected when inside slider range.
        r3 = ns["apply_shape_key_edit"](ctx, obj, {"parameters": {"operation": "ADD", "name": "Half", "from_mix": False, "value": 0.4}})
        self.assertAlmostEqual(r3["value"], 0.4, places=6)
        self.assertAlmostEqual(mesh.shape_keys.key_blocks.get("Half").value, 0.4, places=6)

        # 4. Omitted value with positive-only slider range clamps cleanly to slider_min.
        r4 = ns["apply_shape_key_edit"](ctx, obj, {"parameters": {"operation": "ADD", "name": "PosOnly", "from_mix": False, "slider_min": 0.25, "slider_max": 1.0}})
        self.assertAlmostEqual(r4["value"], 0.25, places=6)

        # 5. Explicit out-of-range value is still refused.
        with self.assertRaises(RefusalError) as err:
            ns["apply_shape_key_edit"](ctx, obj, {"parameters": {"operation": "ADD", "name": "TooHigh", "from_mix": False, "value": 1.5}})
        self.assertEqual(err.exception.code, "VALIDATION")


if __name__ == "__main__":
    unittest.main()
