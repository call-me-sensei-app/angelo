# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Wave 2B-2 Live GN capability registry & modifier-aware bounds (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import ast
import math
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import node_generic, v330_live_gn_registry as reg  # noqa: E402
from angelo_agent.action_schema_types import MAX_EVALUATED_VERTICES  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402


class _FakeSocket:
    def __init__(self, name, stype="VALUE", default_value=0.0, *, identifier=None, enabled=True):
        self.name, self.identifier, self.type, self.default_value, self.enabled = name, identifier or name, stype, default_value, enabled
        self.is_linked, self.links = False, []

class _FakeNode:
    def __init__(self, bl_idname, name=None, *, inputs=(), outputs=(), **props):
        self.bl_idname, self.name, self.inputs, self.outputs = bl_idname, name or bl_idname, list(inputs), list(outputs)
        self.mute, self.location = False, (0.0, 0.0)
        for k, v in props.items(): setattr(self, k, v)

class _FakeLink:
    def __init__(self, from_node, from_socket, to_node, to_socket, *, is_muted=False):
        self.from_node, self.from_socket, self.to_node, self.to_socket = from_node, from_socket, to_node, to_socket
        self.is_valid, self.is_muted = True, is_muted
        to_socket.is_linked = True; to_socket.links.append(self)

class _FakeIfaceItem:
    def __init__(self, name, in_out, socket_type, identifier, default_value=None, min_value=None, max_value=None):
        self.item_type, self.name, self.in_out, self.socket_type = "SOCKET", name, in_out, socket_type
        self.identifier, self.default_value, self.min_value, self.max_value = identifier, default_value, min_value, max_value

class _FakeTree(dict):
    def __init__(self, nodes=(), links=(), iface_items=()):
        super().__init__()
        self.bl_idname, self.name, self.nodes, self.links = "GeometryNodeTree", "TestTree", list(nodes), list(links)
        self.interface = SimpleNamespace(items_tree=list(iface_items))
        self.library, self.animation_data, self.is_tool, self.node_tool_idname = None, None, False, ""

class _FakeModifier(dict):
    def __init__(self, node_group, *, props_inputs=None, legacy_inputs=None):
        super().__init__(legacy_inputs or {})
        self.type, self.name, self.node_group = "NODES", "GeometryNodes", node_group
        self.properties = SimpleNamespace(inputs=props_inputs) if props_inputs is not None else None


def _build_stairs_mock(suffix="", rise_default=0.18, reverse_order=False):
    iface = [
        _FakeIfaceItem("Geometry", "INPUT", "NodeSocketGeometry", "Socket_0"),
        _FakeIfaceItem("Steps", "INPUT", "NodeSocketInt", "Socket_1", 12, 2, 120),
        _FakeIfaceItem("Rise", "INPUT", "NodeSocketFloat", "Socket_2", rise_default, 0.05, 1.0),
        _FakeIfaceItem("Run", "INPUT", "NodeSocketFloat", "Socket_3", 0.28, 0.1, 2.0),
        _FakeIfaceItem("Width", "INPUT", "NodeSocketFloat", "Socket_4", 1.2, 0.3, 10.0),
        _FakeIfaceItem("Geometry", "OUTPUT", "NodeSocketGeometry", "Socket_5"),
    ]
    inp = _FakeNode("NodeGroupInput", "Group Input" + suffix, outputs=[
        _FakeSocket("Geometry", "GEOMETRY", identifier="Socket_0"),
        _FakeSocket("Steps", "INT", 12, identifier="Socket_1"),
        _FakeSocket("Rise", "VALUE", rise_default, identifier="Socket_2"),
        _FakeSocket("Run", "VALUE", 0.28, identifier="Socket_3"),
        _FakeSocket("Width", "VALUE", 1.2, identifier="Socket_4"),
    ])
    line = _FakeNode("GeometryNodeMeshLine", "Mesh Line" + suffix, mode="OFFSET",
                     inputs=[_FakeSocket("Count", "INT", 10)], outputs=[_FakeSocket("Mesh", "GEOMETRY")])
    cube = _FakeNode("GeometryNodeMeshCube", "Cube" + suffix,
                     inputs=[_FakeSocket("Vertices X", "INT", 2), _FakeSocket("Vertices Y", "INT", 2),
                             _FakeSocket("Vertices Z", "INT", 2)],
                     outputs=[_FakeSocket("Mesh", "GEOMETRY")])
    inst = _FakeNode("GeometryNodeInstanceOnPoints", "Instance" + suffix,
                     inputs=[_FakeSocket("Points", "GEOMETRY"), _FakeSocket("Instance", "GEOMETRY")],
                     outputs=[_FakeSocket("Instances", "GEOMETRY")])
    out = _FakeNode("NodeGroupOutput", "Group Output" + suffix,
                    inputs=[_FakeSocket("Geometry", "GEOMETRY", identifier="Socket_5")])
    links = [
        _FakeLink(inp, inp.outputs[1], line, line.inputs[0]),
        _FakeLink(line, line.outputs[0], inst, inst.inputs[0]),
        _FakeLink(cube, cube.outputs[0], inst, inst.inputs[1]),
        _FakeLink(inst, inst.outputs[0], out, out.inputs[0]),
    ]
    nodes = [inp, line, cube, inst, out]
    if reverse_order:
        nodes = list(reversed(nodes))
        links = list(reversed(links))
    tree = _FakeTree(nodes=nodes, links=links, iface_items=iface)
    tree["angelo_generate_kit"] = "STAIRS"
    return tree


def _build_subdivide_patch_tree(use_clamp=False, use_math=False, use_random=False):
    iface = [
        _FakeIfaceItem("Geometry", "INPUT", "NodeSocketGeometry", "Socket_0"),
        _FakeIfaceItem("Level", "INPUT", "NodeSocketInt", "Socket_1", 1, 0, 6),
        _FakeIfaceItem("Geometry", "OUTPUT", "NodeSocketGeometry", "Socket_2"),
    ]
    inp = _FakeNode("NodeGroupInput", outputs=[
        _FakeSocket("Geometry", "GEOMETRY", identifier="Socket_0"),
        _FakeSocket("Level", "INT", 1, identifier="Socket_1"),
    ])
    sub = _FakeNode("GeometryNodeSubdivideMesh",
                    inputs=[_FakeSocket("Mesh", "GEOMETRY"), _FakeSocket("Level", "INT", 1)],
                    outputs=[_FakeSocket("Mesh", "GEOMETRY")])
    out = _FakeNode("NodeGroupOutput", inputs=[_FakeSocket("Geometry", "GEOMETRY", identifier="Socket_2")])
    nodes = [inp, sub, out]
    links = [_FakeLink(inp, inp.outputs[0], sub, sub.inputs[0]), _FakeLink(sub, sub.outputs[0], out, out.inputs[0])]
    if use_random:
        rnd = _FakeNode("FunctionNodeRandomValue", data_type="INT",
                        inputs=[_FakeSocket("Min", "INT", 0), _FakeSocket("Max", "INT", 4)],
                        outputs=[_FakeSocket("Value", "INT")])
        nodes.append(rnd)
        links.append(_FakeLink(rnd, rnd.outputs[0], sub, sub.inputs[1]))
    elif use_clamp:
        clp = _FakeNode("ShaderNodeClamp", clamp_type="MINMAX",
                        inputs=[_FakeSocket("Value", "VALUE", 1.0), _FakeSocket("Min", "VALUE", 0.0), _FakeSocket("Max", "VALUE", 3.0)],
                        outputs=[_FakeSocket("Result", "VALUE")])
        nodes.append(clp)
        links.append(_FakeLink(inp, inp.outputs[1], clp, clp.inputs[0]))
        links.append(_FakeLink(clp, clp.outputs[0], sub, sub.inputs[1]))
    elif use_math:
        mth = _FakeNode("ShaderNodeMath", operation="ADD",
                        inputs=[_FakeSocket("Value", "VALUE", 0.0, identifier="Value"),
                                _FakeSocket("Value", "VALUE", 1.0, identifier="Value_001")],
                        outputs=[_FakeSocket("Value", "VALUE")])
        nodes.append(mth)
        links.append(_FakeLink(inp, inp.outputs[1], mth, mth.inputs[0]))
        links.append(_FakeLink(mth, mth.outputs[0], sub, sub.inputs[1]))
    else:
        links.append(_FakeLink(inp, inp.outputs[1], sub, sub.inputs[1]))
    return _FakeTree(nodes=nodes, links=links, iface_items=iface)


class TestWave2B2Hygiene(unittest.TestCase):
    def test_line_limits_spdx_and_pure_import(self):
        limits = {
            "scripts/addons_core/angelo_agent/v330_live_gn_registry.py": 500,
            "scripts/addons_core/angelo_agent/generate_kit_gn.py": 380,
            "scripts/addons_core/angelo_agent/action_budget.py": 500,
            "scripts/addons_core/angelo_agent/node_generic.py": 450,
            "scripts/addons_core/angelo_agent/v330_domain_nodes_scene_ops.py": 450,
            "scripts/addons_core/angelo_agent/scene_catalog_graphs.py": 320,
        }
        for rel, cap in limits.items():
            text = (ROOT / rel).read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLessEqual(len(lines), cap, f"{rel} has {len(lines)} lines (> {cap})")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0])
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1])
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"Wildcard import in {rel}")
        code = (
            "import sys; sys.modules['bpy'] = None; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(ADDON_PARENT)!r}); "
            "from angelo_agent import v330_live_gn_registry, node_generic; print('NO_NUMPY_OK')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)


class TestGraphFingerprintAndTamperDetection(unittest.TestCase):
    def test_fingerprint_invariant_to_renames_order_and_float32_drift(self):
        t1 = _build_stairs_mock(suffix="", rise_default=0.18, reverse_order=False)
        t2 = _build_stairs_mock(suffix=".001", rise_default=0.18000000715, reverse_order=True)
        for n in t2.nodes:
            n.location = (999.0, -420.0)
        fp1 = reg.compute_tree_fingerprint(t1)
        fp2 = reg.compute_tree_fingerprint(t2)
        self.assertEqual(len(fp1), 64)
        self.assertEqual(fp1, fp2)

    def test_bare_custom_prop_without_manifest_never_trusted(self):
        t = _build_stairs_mock()
        mod = _FakeModifier(t, props_inputs={"Socket_1": SimpleNamespace(value=12, type="VALUE")})
        self.assertIsNone(reg.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), mod, 8))

    def test_tampering_node_link_mute_mode_or_default_fails_closed(self):
        # 1. Add denied node keeping old manifest
        t = _build_stairs_mock()
        reg.stamp_verified_tree(t, source_kind="generate_kit", generator="STAIRS")
        t.nodes.append(_FakeNode("GeometryNodeSimulationInput"))
        ok, _, reason = reg.verify_tree_manifest(t)
        self.assertFalse(ok)
        self.assertEqual(reason, "fingerprint_mismatch")
        mod = _FakeModifier(t, props_inputs={"Socket_1": SimpleNamespace(value=10, type="VALUE")})
        with self.assertRaises(RefusalError):
            reg.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), mod, 8)

        # 2. Remove a link keeping old manifest
        t2 = _build_stairs_mock()
        reg.stamp_verified_tree(t2, source_kind="generate_kit", generator="STAIRS")
        t2.links.pop()
        self.assertEqual(reg.verify_tree_manifest(t2)[2], "fingerprint_mismatch")

        # 3. Mute a node or change mode prop
        t3 = _build_stairs_mock()
        reg.stamp_verified_tree(t3, source_kind="generate_kit", generator="STAIRS")
        t3.nodes[1].mode = "END_POINTS"
        self.assertEqual(reg.verify_tree_manifest(t3)[2], "fingerprint_mismatch")

        # 4. Change unlinked default value (e.g. cube vertices -> 999)
        t4 = _build_stairs_mock()
        reg.stamp_verified_tree(t4, source_kind="generate_kit", generator="STAIRS")
        t4.nodes[2].inputs[0].default_value = 999
        self.assertEqual(reg.verify_tree_manifest(t4)[2], "fingerprint_mismatch")

        # 5. Even if re-stamped, denied node in node_graph_patch MUST fail closed!
        t5 = _build_subdivide_patch_tree()
        t5.nodes.append(_FakeNode("GeometryNodeSimulationInput"))
        reg.stamp_verified_tree(t5, source_kind="node_graph_patch")
        ok5, _, r5 = reg.verify_tree_manifest(t5)
        self.assertFalse(ok5)
        self.assertIn("denied_node:GeometryNodeSimulationInput", r5)

        t6 = _build_subdivide_patch_tree()
        t6.nodes.append(_FakeNode("GeometryNodeObjectInfo", transform_space="RELATIVE"))
        reg.stamp_verified_tree(t6, source_kind="node_graph_patch")
        self.assertFalse(reg.verify_tree_manifest(t6)[0])

    def test_fingerprint_covers_value_nodes_modes_ramps_curves_and_iface_defaults(self):
        # 1. FunctionNodeInputInt.integer & ShaderNodeValue output default
        val_n = _FakeNode("ShaderNodeValue", outputs=[_FakeSocket("Value", "VALUE", 1.0)])
        int_n = _FakeNode("FunctionNodeInputInt", integer=3, outputs=[_FakeSocket("Integer", "INT")])
        clp_n = _FakeNode("ShaderNodeClamp", clamp_type="MINMAX")
        bool_n = _FakeNode("GeometryNodeMeshBoolean", solver="EXACT")
        ramp_n = _FakeNode("ShaderNodeValToRGB", color_ramp=SimpleNamespace(
            color_mode="RGB", interpolation="LINEAR",
            elements=[SimpleNamespace(position=0.0, color=(0.0, 0.0, 0.0, 1.0))],
        ))
        curv_n = _FakeNode("ShaderNodeFloatCurve", mapping=SimpleNamespace(
            curves=[SimpleNamespace(points=[SimpleNamespace(location=(0.0, 0.0), handle_type="AUTO")])],
        ))
        iface = [_FakeIfaceItem("Steps", "INPUT", "NodeSocketInt", "Socket_1", default_value=5)]
        t = _FakeTree(nodes=[val_n, int_n, clp_n, bool_n, ramp_n, curv_n], iface_items=iface)
        fp0 = reg.compute_tree_fingerprint(t)
        int_n.integer = 4
        self.assertNotEqual(reg.compute_tree_fingerprint(t), fp0); int_n.integer = 3
        val_n.outputs[0].default_value = 9.0
        self.assertNotEqual(reg.compute_tree_fingerprint(t), fp0); val_n.outputs[0].default_value = 1.0
        clp_n.clamp_type = "RANGE"
        self.assertNotEqual(reg.compute_tree_fingerprint(t), fp0); clp_n.clamp_type = "MINMAX"
        bool_n.solver = "FLOAT"
        self.assertNotEqual(reg.compute_tree_fingerprint(t), fp0); bool_n.solver = "EXACT"
        ramp_n.color_ramp.elements[0].position = 0.5
        self.assertNotEqual(reg.compute_tree_fingerprint(t), fp0); ramp_n.color_ramp.elements[0].position = 0.0
        curv_n.mapping.curves[0].points[0].location = (0.5, 0.9)
        self.assertNotEqual(reg.compute_tree_fingerprint(t), fp0); curv_n.mapping.curves[0].points[0].location = (0.0, 0.0)
        iface[0].default_value = 99
        self.assertNotEqual(reg.compute_tree_fingerprint(t), fp0)


class TestModifierAwareBoundsAndKits(unittest.TestCase):
    def test_verified_kit_bounds_and_safety_ceilings(self):
        t = _build_stairs_mock()
        reg.stamp_verified_tree(t, source_kind="generate_kit", generator="STAIRS")
        mod_ok = _FakeModifier(t, props_inputs={"Socket_1": SimpleNamespace(value=18, type="VALUE")})
        b = reg.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), mod_ok, 0)
        self.assertEqual(b, 18 * 32 + 32)
        # Legacy mod[sid] fallback
        mod_leg = _FakeModifier(t, legacy_inputs={"Socket_1": 25})
        self.assertEqual(reg.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), mod_leg, 0), 25 * 32 + 32)
        # Over safety ceiling -> LIMIT_EXCEEDED
        mod_hi = _FakeModifier(t, props_inputs={"Socket_1": SimpleNamespace(value=500, type="VALUE")})
        with self.assertRaises(RefusalError) as ctx:
            reg.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), mod_hi, 0)
        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")
        # Attribute-driven amplifier -> UNSUPPORTED
        mod_attr = _FakeModifier(t, props_inputs={"Socket_1": SimpleNamespace(value=12, type="ATTRIBUTE")})
        with self.assertRaises(RefusalError) as ctx2:
            reg.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), mod_attr, 0)
        self.assertEqual(ctx2.exception.code, "UNSUPPORTED")

    def test_scatter_kit_object_info_policy_and_staged_refs(self):
        iface = [
            _FakeIfaceItem("Geometry", "INPUT", "NodeSocketGeometry", "Socket_0"),
            _FakeIfaceItem("Surface", "INPUT", "NodeSocketObject", "Socket_1"),
            _FakeIfaceItem("Instance", "INPUT", "NodeSocketObject", "Socket_2"),
            _FakeIfaceItem("Density", "INPUT", "NodeSocketFloat", "Socket_3", 1.0, 0.01, 500.0),
            _FakeIfaceItem("Min Distance", "INPUT", "NodeSocketFloat", "Socket_4", 0.5, 0.0, 100.0),
            _FakeIfaceItem("Geometry", "OUTPUT", "NodeSocketGeometry", "Socket_5"),
        ]
        inp = _FakeNode("NodeGroupInput", outputs=[
            _FakeSocket("Geometry", "GEOMETRY", identifier="Socket_0"),
            _FakeSocket("Surface", "OBJECT", None, identifier="Socket_1"),
            _FakeSocket("Instance", "OBJECT", None, identifier="Socket_2"),
            _FakeSocket("Density", "VALUE", 1.0, identifier="Socket_3"),
        ])
        oi1 = _FakeNode("GeometryNodeObjectInfo", transform_space="RELATIVE",
                        inputs=[_FakeSocket("Object", "OBJECT", None)], outputs=[_FakeSocket("Geometry", "GEOMETRY")])
        oi2 = _FakeNode("GeometryNodeObjectInfo", transform_space="ORIGINAL",
                        inputs=[_FakeSocket("Object", "OBJECT", None)], outputs=[_FakeSocket("Geometry", "GEOMETRY")])
        links = [_FakeLink(inp, inp.outputs[1], oi1, oi1.inputs[0]), _FakeLink(inp, inp.outputs[2], oi2, oi2.inputs[0])]
        tree = _FakeTree(nodes=[inp, oi1, oi2], links=links, iface_items=iface)
        tree["angelo_generate_kit"] = "SCATTER"
        reg.stamp_verified_tree(tree, source_kind="generate_kit", generator="SCATTER")
        self.assertTrue(reg.verify_tree_manifest(tree)[0])

        surf = SimpleNamespace(type="MESH", data=SimpleNamespace(vertices=[0]*4, edges=[0]*4, polygons=[0]*1, loops=[0]*4))
        inst = SimpleNamespace(type="MESH", data=SimpleNamespace(vertices=[0]*8, edges=[0]*12, polygons=[0]*6, loops=[0]*24))
        staged_set = (surf, inst)
        ctx = SimpleNamespace(assert_staged=lambda o: o if any(o is s for s in staged_set) else (_ for _ in ()).throw(RefusalError("unstaged", code="VALIDATION")))
        mod = _FakeModifier(tree, props_inputs={
            "Socket_1": SimpleNamespace(value=surf, type="VALUE"),
            "Socket_2": SimpleNamespace(value=inst, type="VALUE"),
            "Socket_3": SimpleNamespace(value=2.0, type="VALUE"),
            "Socket_4": SimpleNamespace(value=0.5, type="VALUE"),
        })
        b = reg.verify_and_bound_live_gn(ctx, SimpleNamespace(), mod, 16, lambda: 100.0)
        self.assertGreater(b, 0)
        self.assertLessEqual(b, MAX_EVALUATED_VERTICES)

        # Unstaged object ref MUST fail closed!
        rogue = SimpleNamespace(type="MESH", data=surf.data)
        mod_bad = _FakeModifier(tree, props_inputs={"Socket_1": SimpleNamespace(value=rogue, type="VALUE"),
                                                    "Socket_3": SimpleNamespace(value=1.0, type="VALUE")})
        with self.assertRaises(RefusalError):
            reg.verify_and_bound_live_gn(ctx, SimpleNamespace(), mod_bad, 16, lambda: 100.0)

    def test_node_generic_tree_bound_with_modifier_group_input_clamp_math_and_random_refusal(self):
        # Direct NodeGroupInput -> SubdivideMesh.Level
        t_dir = _build_subdivide_patch_tree()
        # Without modifier -> still refuses AMPLIFIER_INPUT_LINKED!
        with self.assertRaisesRegex(node_generic.NodeRuleError, "AMPLIFIER_INPUT_LINKED"):
            node_generic.tree_bound(t_dir, 24)
        mod_2 = _FakeModifier(t_dir, props_inputs={"Socket_1": SimpleNamespace(value=2, type="VALUE")})
        self.assertEqual(node_generic.tree_bound(t_dir, 24, modifier=mod_2), 24 * 16)

        # Clamped NodeGroupInput -> SubdivideMesh.Level (input=99 clamped to 3 -> 24 * 64)
        t_clp = _build_subdivide_patch_tree(use_clamp=True)
        mod_99 = _FakeModifier(t_clp, props_inputs={"Socket_1": SimpleNamespace(value=99, type="VALUE")})
        self.assertEqual(node_generic.tree_bound(t_clp, 24, modifier=mod_99), 24 * 64)

        # Simple Math ADD (+1) -> Level=1+1=2 -> 24 * 16
        t_math = _build_subdivide_patch_tree(use_math=True)
        mod_1 = _FakeModifier(t_math, props_inputs={"Socket_1": SimpleNamespace(value=1, type="VALUE")})
        self.assertEqual(node_generic.tree_bound(t_math, 24, modifier=mod_1), 24 * 16)

        # RandomValue driving amplifier -> MUST fail closed!
        t_rnd = _build_subdivide_patch_tree(use_random=True)
        mod_r = _FakeModifier(t_rnd, props_inputs={"Socket_1": SimpleNamespace(value=1, type="VALUE")})
        with self.assertRaisesRegex(node_generic.NodeRuleError, "AMPLIFIER_INPUT_LINKED"):
            node_generic.tree_bound(t_rnd, 24, modifier=mod_r)

        # Over-budget direct NodeGroupInput (Level=10 on 24 loops) -> LIMIT_EXCEEDED via verify_and_bound_live_gn
        reg.stamp_verified_tree(t_dir, source_kind="node_graph_patch")
        mod_10 = _FakeModifier(t_dir, props_inputs={"Socket_1": SimpleNamespace(value=10, type="VALUE")})
        with self.assertRaises(RefusalError) as ctx:
            reg.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), mod_10, 24)
        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")

    def test_spoofed_kit_and_non_count_node_modes_refused(self):
        # Spoofed STAIRS manifest with SubdivisionSurface(12) MUST be caught by tree_bound!
        t = _build_stairs_mock()
        sub = _FakeNode("GeometryNodeSubdivisionSurface",
                        inputs=[_FakeSocket("Mesh", "GEOMETRY"), _FakeSocket("Level", "INT", 12)],
                        outputs=[_FakeSocket("Mesh", "GEOMETRY")])
        t.nodes.append(sub)
        t.links.append(_FakeLink(t.nodes[2], t.nodes[2].outputs[0], sub, sub.inputs[0]))
        reg.stamp_verified_tree(t, source_kind="generate_kit", generator="STAIRS")
        mod = _FakeModifier(t, props_inputs={"Socket_1": SimpleNamespace(value=4, type="VALUE")})
        with self.assertRaises(RefusalError) as ctx:
            reg.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), mod, 8)
        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")

        # Non-COUNT modes on ResampleCurve, CurveToPoints, MeshLine refused with UNSUPPORTED
        for bad_node in (
            _FakeNode("GeometryNodeResampleCurve", mode="LENGTH", inputs=[_FakeSocket("Curve", "GEOMETRY"), _FakeSocket("Count", "INT", 10)], outputs=[_FakeSocket("Curve", "GEOMETRY")]),
            _FakeNode("GeometryNodeResampleCurve", inputs=[_FakeSocket("Curve", "GEOMETRY"), _FakeSocket("Mode", "MENU", "LENGTH"), _FakeSocket("Count", "INT", 10)], outputs=[_FakeSocket("Curve", "GEOMETRY")]),
            _FakeNode("GeometryNodeCurveToPoints", mode="EVALUATED", inputs=[_FakeSocket("Curve", "GEOMETRY"), _FakeSocket("Count", "INT", 10)], outputs=[_FakeSocket("Points", "GEOMETRY")]),
            _FakeNode("GeometryNodeMeshLine", mode="END_POINTS", count_mode="RESOLUTION", inputs=[_FakeSocket("Count", "INT", 10, enabled=False)], outputs=[_FakeSocket("Mesh", "GEOMETRY")]),
        ):
            with self.subTest(node=bad_node.bl_idname), self.assertRaises(node_generic.NodeRuleError) as nctx:
                node_generic.tree_bound(_FakeTree(nodes=[bad_node]), 8)
            self.assertEqual(nctx.exception.code, "UNSUPPORTED")

        # find_socket ignores disabled socket even when matched by identifier
        dis = _FakeSocket("Count", "INT", 10, identifier="Count", enabled=False)
        self.assertIsNone(node_generic.find_socket([dis], "Count"))


class TestTransformOnlyExemptionAndMetadata(unittest.TestCase):
    def test_transform_independence_and_bypass_rules(self):
        clean_tree = _build_subdivide_patch_tree()
        self.assertTrue(reg.is_transform_independent_gn(clean_tree))

        orig_oi = _FakeTree(nodes=[_FakeNode("GeometryNodeObjectInfo", transform_space="ORIGINAL")])
        self.assertFalse(reg.is_transform_independent_gn(orig_oi))

        for bad_node in (
            _FakeNode("GeometryNodeObjectInfo", transform_space="RELATIVE"),
            _FakeNode("GeometryNodeSelfObject"),
            _FakeNode("GeometryNodeInputActiveCamera"),
            _FakeNode("GeometryNodeCollectionInfo"),
            _FakeNode("GeometryNodeSimulationInput"),
            _FakeNode("ShaderNodeScript"),
        ):
            self.assertFalse(reg.is_transform_independent_gn(_FakeTree(nodes=[bad_node])), bad_node.bl_idname)

        obj = SimpleNamespace(name="Cube")
        mod_clean = _FakeModifier(clean_tree, props_inputs={"Socket_1": SimpleNamespace(value=1, type="VALUE")})
        ctx_xform = SimpleNamespace(objects={"o1": obj}, operations=[{"kind": "transform", "target": "o1"}])
        ctx_mut = SimpleNamespace(objects={"o1": obj}, operations=[{"kind": "transform", "target": "o1"}, {"kind": "mesh_bevel", "target": "o1"}])
        ctx_operand = SimpleNamespace(objects={"o1": obj}, operations=[
            {"kind": "transform", "target": "o1"},
            {"kind": "modifier_add", "target": "o2", "parameters": {"settings": {"operand": "o1"}}},
        ])
        ctx_empty_refs = SimpleNamespace(objects={}, operations=[{"kind": "transform", "target": "o1"}])
        self.assertTrue(reg.allow_transform_only_bypass(ctx_xform, obj, mod_clean))
        self.assertFalse(reg.allow_transform_only_bypass(ctx_mut, obj, mod_clean))
        self.assertFalse(reg.allow_transform_only_bypass(ctx_operand, obj, mod_clean))
        self.assertFalse(reg.allow_transform_only_bypass(ctx_empty_refs, obj, mod_clean))
        self.assertFalse(reg.allow_transform_only_bypass(SimpleNamespace(), obj, mod_clean))

        # Unmanifested transform-only tree STILL enforces tree_bound!
        boom_tree = _FakeTree(nodes=[_FakeNode("GeometryNodeSubdivisionSurface",
                                               inputs=[_FakeSocket("Mesh", "GEOMETRY"), _FakeSocket("Level", "INT", 10)],
                                               outputs=[_FakeSocket("Mesh", "GEOMETRY")])])
        boom_inp = _FakeNode("NodeGroupInput", outputs=[_FakeSocket("Geometry", "GEOMETRY")])
        boom_tree.nodes.insert(0, boom_inp)
        boom_tree.links.append(_FakeLink(boom_inp, boom_inp.outputs[0], boom_tree.nodes[1], boom_tree.nodes[1].inputs[0]))
        with self.assertRaises(RefusalError) as bctx:
            reg.verify_and_bound_live_gn(ctx_xform, obj, _FakeModifier(boom_tree), 24)
        self.assertEqual(bctx.exception.code, "LIMIT_EXCEEDED")

        # Real stage context wiring in program_objects & program_stage_bundle
        po_src = (ADDON_PARENT / "angelo_agent" / "program_objects.py").read_text(encoding="utf-8")
        psb_src = (ADDON_PARENT / "angelo_agent" / "program_stage_bundle.py").read_text(encoding="utf-8")
        self.assertIn("program_operations", po_src)
        self.assertIn("operations=program_ops", po_src)
        self.assertIn("program_operations", psb_src)
        self.assertIn("operations=program_ops", psb_src)

        # Tampered manifest tree MUST NEVER bypass even on transform-only program!
        tampered = _build_stairs_mock()
        reg.stamp_verified_tree(tampered, source_kind="generate_kit", generator="STAIRS")
        tampered.nodes.append(_FakeNode("GeometryNodeMeshCube"))
        self.assertFalse(reg.allow_transform_only_bypass(ctx_xform, obj, _FakeModifier(tampered)))

    def test_coercion_and_revision_metadata(self):
        self.assertEqual(reg.coerce_socket_value("NodeSocketInt", 18.0), 18)
        self.assertIs(type(reg.coerce_socket_value("NodeSocketInt", 18.0)), int)
        with self.assertRaises(RefusalError):
            reg.coerce_socket_value("NodeSocketInt", 18.5)
        with self.assertRaises(RefusalError):
            reg.coerce_socket_value("NodeSocketInt", True)

        t = _build_stairs_mock()
        t.interface.items_tree.append(_FakeIfaceItem("Mask", "OUTPUT", "NodeSocketFloat", "Socket_6"))
        reg.stamp_verified_tree(t, source_kind="generate_kit", generator="STAIRS")
        mod_a = _FakeModifier(t, props_inputs={"Socket_1": SimpleNamespace(value=10, type="ATTRIBUTE", attribute_name="steps_attr")})
        mod_a.properties.outputs = {"Socket_6": SimpleNamespace(attribute_name="out_mask")}
        mod_a.bakes = [SimpleNamespace(bake_id=1, bake_mode="STILL", frame_start=1, frame_end=1, use_custom_path=False, directory="")]
        mod_b = _FakeModifier(t, props_inputs={"Socket_1": SimpleNamespace(value=18, type="VALUE")})
        meta_reader = SimpleNamespace(resource=lambda x: {"name": x.name}, settings=lambda x, f: {}, safe_value=lambda v: v)
        work = SimpleNamespace(take=lambda **kw: None)
        m1 = reg.read_verified_live_gn_metadata(mod_a, meta_reader, work, ())
        m2 = reg.read_verified_live_gn_metadata(mod_b, meta_reader, work, ())
        self.assertEqual(m1["revision_limitations"], [])
        self.assertEqual(m1["fingerprint"], m2["fingerprint"])
        self.assertNotEqual(m1["socket_values"]["Socket_1"]["value"], m2["socket_values"]["Socket_1"]["value"])
        self.assertEqual(m1["socket_values"]["Socket_1"]["attribute_name"], "steps_attr")
        self.assertEqual(m1["output_attributes"]["Socket_6"]["attribute_name"], "out_mask")
        self.assertEqual(len(m1["bakes"]), 1)
        # Tamper invalidates metadata -> returns None (fail closed)
        t.nodes[1].mute = True
        self.assertIsNone(reg.read_verified_live_gn_metadata(mod_a, meta_reader, work, ()))


if __name__ == "__main__":
    unittest.main()
