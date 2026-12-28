# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for Wave 2A-3: Structured Error Envelope v2, Non-Counting Schema Errors,
Multi-Op Batch Validation, and Live NODE_TYPE Socket Introspection."""

import suite_isolation  # noqa: F401

import ast
import json
import subprocess
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock
from unittest.mock import Mock

HERE = Path(__file__).resolve().parent
ADDON_PARENT = HERE.parents[2] / "scripts/addons_core"
for _p in (str(ADDON_PARENT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from claude_protocol_fixtures import ClaudeAdapterFixture  # noqa: E402
from test_native_claude_direct_tools import DirectFixture, answering  # noqa: E402
from angelo_agent import (  # noqa: E402
    agent_catalog_ux,
    claude_direct,
    handles_v2,
    program_spec,
    query_tool_ops,
    query_tool_spec,
    refusal_codes,
    rna_rules,
    schema_dialects,
    v330_error_envelope,
    v330_tools_registry,
)

EPOCH = "a" * 32
H1 = f"scn:{EPOCH}:1"
REV1, REV2 = "1" * 64, "2" * 64


class _FakeNodeSocket:
    def __init__(self, name, identifier, sock_type, default_value=None, *, is_multi_input=False, enabled=True):
        self.name, self.identifier, self.type = name, identifier, sock_type
        self.default_value, self.is_multi_input, self.enabled = default_value, is_multi_input, enabled

class _FakeEnumItem:
    def __init__(self, identifier): self.identifier = identifier

class _FakeRnaProp:
    def __init__(self, identifier, prop_type, default=None, *, enum_items=(), is_readonly=False, is_hidden=False):
        self.identifier, self.type, self.default = identifier, prop_type, default
        self.enum_items = [_FakeEnumItem(i) for i in enum_items]
        self.is_readonly, self.is_hidden = is_readonly, is_hidden

class _FakeBpy:
    """Minimal duck-typed Blender 5.3 ``bpy`` double verifying temp NodeTree lifecycle."""
    def __init__(self, node_factories, *, fail_on=(), py_subclasses=()):
        self._factories, self._fail_on = dict(node_factories), set(fail_on)
        self.created_trees, self.removed_trees, self._active_trees, self.instantiated = [], [], [], []
        types_ns = SimpleNamespace()
        for bl_idname, meta in self._factories.items():
            setattr(types_ns, bl_idname, SimpleNamespace(bl_label=meta["bl_label"], bl_rna=SimpleNamespace(name=meta["bl_label"])))
        types_ns.ShaderNode = SimpleNamespace(bl_label="ShaderNode")
        types_ns.GeometryNodeTree = SimpleNamespace(bl_label="GeometryNodeTree")
        if py_subclasses:
            py_set = set(py_subclasses)
            types_ns.Node = SimpleNamespace(bl_rna_get_subclass_py=lambda n: (object if n in py_set else None))
        self.types, owner = types_ns, self

        class _Nodes:
            def __init__(self, tree): self._tree = tree
            def new(self, bl_idname):
                owner.instantiated.append(bl_idname)
                if bl_idname in owner._fail_on or bl_idname not in owner._factories:
                    raise RuntimeError(f"Node type {bl_idname} undefined")
                spec = owner._factories[bl_idname]
                if callable(spec.get("on_new")): spec["on_new"]()
                node = SimpleNamespace(
                    bl_idname=bl_idname, bl_label=spec["bl_label"],
                    inputs=list(spec.get("inputs", ())), outputs=list(spec.get("outputs", ())),
                    bl_rna=SimpleNamespace(name=spec["bl_label"], properties=list(spec.get("rna_props", ()))),
                )
                for p in spec.get("rna_props", ()):
                    if not hasattr(node, p.identifier): setattr(node, p.identifier, p.default)
                return node

        class _NodeGroups:
            def new(self, name, tree_type):
                tree = SimpleNamespace(name=name, type=tree_type)
                tree.nodes = _Nodes(tree)
                owner.created_trees.append((name, tree_type)); owner._active_trees.append(tree)
                return tree
            def remove(self, tree):
                owner.removed_trees.append((tree.name, tree.type)); owner._active_trees.remove(tree)
        self.data = SimpleNamespace(node_groups=_NodeGroups())


class HygieneAndNoNumpyTests(unittest.TestCase):
    def test_line_limits_spdx_no_star_imports_and_no_numpy_ok(self):
        addon = ADDON_PARENT / "angelo_agent"
        caps = {
            "v330_error_envelope.py": 350,
            "handles_v2.py": 440,
            "claude_direct.py": 500,
            "query_tool_spec.py": 350,
            "query_tool_ops.py": 450,
            "agent_catalog_ux.py": 500,
            "v330_tools_registry.py": 450,
        }
        pure_mods = {"v330_error_envelope.py", "handles_v2.py", "query_tool_spec.py", "program_spec.py", "v330_tools_registry.py"}
        for fname, limit in caps.items():
            path = addon / fname
            src = path.read_text(encoding="utf-8")
            self.assertLessEqual(len(src.splitlines()), limit, f"{fname} has {len(src.splitlines())} lines (> {limit})")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", src[:200], fname)
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", src[:200], fname)
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"star import in {fname}")
                if fname in pure_mods:
                    if isinstance(node, ast.Import):
                        self.assertFalse({a.name.split(".")[0] for a in node.names} & {"bpy", "bmesh", "mathutils", "numpy"}, fname)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        self.assertNotIn(node.module.split(".")[0], {"bpy", "bmesh", "mathutils", "numpy"}, fname)

        code = (
            "import sys; sys.modules.update({'bpy': None, 'bmesh': None, 'mathutils': None, 'numpy': None});"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r});"
            "from angelo_agent import handles_v2, v330_error_envelope, query_tool_spec, program_spec, v330_tools_registry, agent_catalog_ux;"
            "assert 'NODE_TYPE' in query_tool_spec.QUERY_KINDS;"
            "assert v330_error_envelope.SCHEMA_ERROR_CAP >= 12;"
            "print('NO_NUMPY_OK')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)


class ErrorEnvelopeV2Tests(unittest.TestCase):
    def test_v2_fields_backward_compat_and_all_next_enums(self):
        # 1. Schema / param / enum errors -> FIX_AND_RESEND
        e_enum = handles_v2.build_self_healing_error(
            "INVALID_ENUM", "Bad space", op_index=2, kind="transform", path="space",
            got="WRDL", expected=["WORLD", "LOCAL"],
        )
        self.assertEqual((e_enum["ok"], e_enum["error_code"], e_enum["operation_index"], e_enum["op_index"]),
                         (False, "INVALID_ENUM", 2, 2))
        self.assertEqual((e_enum["scene_changed"], e_enum["rolled_back"], e_enum["recoverable"], e_enum["next"]),
                         (False, False, True, "FIX_AND_RESEND"))
        self.assertEqual(e_enum["signature"], e_enum["expected_signature"])
        self.assertIn("transform[", e_enum["expected_signature"])
        self.assertEqual((e_enum["nearest"], e_enum["did_you_mean"], e_enum["retry_with"]["fix"]), (["WORLD"], ["WORLD"], "match_signature"))
        e_kind = handles_v2.build_self_healing_error("UNKNOWN_ACTION_KIND", "Unknown kind", op_index=0, kind="creat_primitive")
        self.assertEqual((e_kind["next"], e_kind["recoverable"], e_kind["scene_changed"], e_kind["retry_with"]["tool"]),
                         ("USE_KIND", True, False, "angelo_action_catalog_search"))
        self.assertIn("create_primitive", e_kind["did_you_mean"])
        self.assertEqual(e_kind["nearest"], e_kind["did_you_mean"])
        e_stale = handles_v2.build_self_healing_error("STALE_REVISION", "Object changed", op_index=1, kind="transform", path=H1, got=REV1, current_revision=REV2)
        self.assertEqual((e_stale["next"], e_stale["recoverable"], e_stale["rolled_back"], e_stale["retry_with"]["tool"]), ("REQUERY", True, False, "angelo_query"))
        self.assertEqual(e_stale["stale_revision_diff"], {"submitted": REV1, "current": REV2})
        e_shim = handles_v2.build_self_healing_error("UNSUPPORTED", "Need custom loop around native op", kind="mesh_extrude", rolled_back=True)
        self.assertEqual((e_shim["next"], e_shim["recoverable"], e_shim["rolled_back"], e_shim["scene_changed"], e_shim["retry_with"].get("use")),
                         ("SHIM_OK", True, True, False, "angelo.run"))
        # 5. Outside native + shim -> RAW_OK ONLY via structured raw_ok / details / denied kind (NEVER message substring!).
        e_raw = handles_v2.build_self_healing_error("UNSUPPORTED", "ShaderNodeScript runs Python", raw_ok=True)
        self.assertEqual((e_raw["next"], e_raw["recoverable"], e_raw["retry_with"]["tool"]), ("RAW_OK", True, "angelo_execute_python"))
        self.assertEqual(v330_error_envelope.build_self_healing_error("UNSUPPORTED", "Denied node", details={"reason": "NODE_TYPE_DENIED"})["next"], "RAW_OK")
        self.assertEqual(handles_v2.build_self_healing_error("UNSUPPORTED", "USD export", kind="usd_stage_edit")["next"], "RAW_OK")
        # Scene-controlled object name inside free-form message MUST NOT steer next=RAW_OK (Fable M-8)!
        e_inj = handles_v2.build_self_healing_error("UNSUPPORTED", "Failed on object 'NODE_TYPE_DENIED raw python reviewed python object_in_use'", kind="mesh_extrude")
        self.assertEqual(e_inj["next"], "SHIM_OK")
        # LIMIT_EXCEEDED MUST NOT be in _SCHEMA_CODES (Fable M-9) and MUST NOT be non-counting!
        self.assertNotIn("LIMIT_EXCEEDED", v330_error_envelope._SCHEMA_CODES)
        e_lim = handles_v2.build_self_healing_error("LIMIT_EXCEEDED", "Too many elements")
        self.assertEqual((e_lim["next"], e_lim["recoverable"], v330_error_envelope.is_non_counting_schema_error(e_lim)), ("USER_ACTION", False, False))
        for code in ("DECLINED", "READ_ONLY", "OWNERSHIP", "CANCELLED", "RECOVERY_REQUIRED"):
            with self.subTest(code=code):
                e_ua = handles_v2.build_self_healing_error(code, "Denied")
                self.assertEqual((e_ua["next"], e_ua["recoverable"]), ("USER_ACTION", False))
        e_dirty = handles_v2.build_self_healing_error("VALIDATION", "Partial", scene_changed=True, recoverable=True)
        self.assertEqual((e_dirty["scene_changed"], e_dirty["next"], e_dirty["recoverable"]), (True, "USER_ACTION", False))

    def test_validate_program_collects_all_invalid_ops_in_single_pass(self):
        ops = [
            # op 0: invalid size (-5), creates alias 'box'
            {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "box", "size": -5}},
            # op 1: valid transform referencing $box (must NOT emit cascading false alias error!)
            {"kind": "transform", "target": "$box", "parameters": {"location": [1, 0, 0]}},
            # op 2: valid primitive
            {"kind": "create_primitive", "target": None, "parameters": {"primitive": "UV_SPHERE", "alias": "ball"}},
            # op 3: unknown action kind with close match
            {"kind": "creat_primitive", "target": None, "parameters": {"primitive": "CUBE"}},
            # op 4..6: valid transforms
            {"kind": "transform", "target": "$ball", "parameters": {"location": [2, 0, 0]}},
            {"kind": "transform", "target": "$box", "parameters": {"scale": [2, 2, 2]}},
            {"kind": "object_rename", "target": "$ball", "parameters": {"name": "SphereA"}},
            # op 7: unknown parameter typo on transform
            {"kind": "transform", "target": "$box", "parameters": {"locaton": [0, 0, 1]}},
        ]
        with self.assertRaises(refusal_codes.RefusalError) as ctx:
            program_spec.validate_program("angelo_scene_program", {"mode": "APPLY", "operations": ops})
        exc = ctx.exception
        self.assertIsInstance(exc, ValueError)
        self.assertEqual(exc.code, "VALIDATION")
        details = refusal_codes.refusal_details(exc)
        self.assertEqual((details["scene_changed"], details["rolled_back"], details["recoverable"]), (False, False, True))
        errors = details["errors"]
        self.assertEqual([e["op_index"] for e in errors], [0, 3, 7], errors)
        self.assertEqual([e["operation_index"] for e in errors], [0, 3, 7])
        self.assertEqual(errors[1]["next"], "USE_KIND")
        self.assertIn("create_primitive", errors[1]["did_you_mean"])
        self.assertEqual(errors[2]["next"], "FIX_AND_RESEND")
        self.assertIn("location", errors[2].get("did_you_mean", []))
        self.assertIn("transform[", errors[2].get("expected_signature", ""))

    def test_validate_program_caps_batch_errors_at_16_and_preserves_property_path_error(self):
        bad_ops = [{"kind": "bogus_kind_%d" % i, "target": None, "parameters": {}} for i in range(20)]
        with self.assertRaises(refusal_codes.RefusalError) as ctx:
            program_spec.validate_program("angelo_scene_program", {"mode": "APPLY", "operations": bad_ops})
        details = refusal_codes.refusal_details(ctx.exception)
        self.assertEqual(len(details["errors"]), v330_error_envelope.MAX_BATCH_ERRORS)
        self.assertEqual(details["truncated_errors"], 4)

        with self.assertRaises(rna_rules.PropertyPathError) as p_ctx:
            program_spec.validate_program("angelo_scene_program", {
                "mode": "APPLY",
                "write_set": [{"handle": H1, "revision": REV1}],
                "operations": [{"kind": "property_keyframe", "target": H1, "parameters": {"values": {"active_material_index": 1}, "frame": 1}}],
            })
        p_details = refusal_codes.refusal_details(p_ctx.exception)
        self.assertEqual(p_details["scene_changed"], False)
        self.assertEqual(len(p_details["errors"]), 1)


class ClaudeDirectNonCountingSchemaErrorTests(ClaudeAdapterFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.host.claude_direct_tools = True

    def run_calls(self, calls, results, reply=""):
        self.process = DirectFixture(calls, reply)
        self.popen_mock.return_value = self.process
        self.host.request_tool = answering(list(results)) if not callable(results) else Mock(side_effect=results)
        return self.provider.run_request(self.host, None, "Build a chair", observation={})

    def payloads(self):
        return [json.loads(ans["result"]["content"][-1]["text"]) for ans in self.process.answers]

    def test_pre_stage_rejected_multi_op_program_returns_envelope_v2_and_all_errors(self):
        bad_prog = ("angelo_scene_program", {
            "mode": "APPLY",
            "operations": [
                {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "a", "size": -2}},
                {"kind": "transform", "target": "$a", "parameters": {"location": [0, 0, 1]}},
                {"kind": "creat_primitive", "target": None, "parameters": {"primitive": "CUBE"}},
            ],
        })
        status = self.run_calls([bad_prog], [])
        self.assertEqual(status, "completed")
        self.host.request_tool.assert_not_called()
        [payload] = self.payloads()
        self.assertEqual((payload["scene_changed"], payload["rolled_back"], payload["recoverable"]), (False, False, True))
        self.assertIn(payload["next"], v330_error_envelope.SCHEMA_RECOVERABLE_NEXT)
        self.assertEqual([e["op_index"] for e in payload["errors"]], [0, 2])

    def test_recoverable_schema_errors_do_not_exhaust_tight_failure_cap(self):
        # 5 consecutive dispatched VALIDATION / STALE_REVISION errors (> FAILED_EDIT_CORRECTIONS=2)
        # MUST NOT hard-close the request, and a 6th valid call succeeds!
        prog_call = ("angelo_scene_program", {
            "mode": "APPLY",
            "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}],
        })
        err_val = {"error": "Invalid enum value", "error_code": "VALIDATION", "scene_changed": False}
        err_stale = {"error": "Stale object revision", "error_code": "STALE_REVISION", "scene_changed": False}
        ok_res = {"success": True, "final": True, "status": "committed", "scene_changed": True}
        status = self.run_calls(
            [prog_call] * 6,
            [dict(err_val), dict(err_stale), dict(err_val), dict(err_stale), dict(err_val), ok_res],
            reply="Built after fixes.",
        )
        self.assertEqual(status, "completed")
        self.assertEqual(self.host.request_tool.call_count, 6)
        ps = self.payloads()
        self.assertEqual((ps[0]["scene_changed"], ps[0]["recoverable"], ps[0]["next"]), (False, True, "FIX_AND_RESEND"))
        self.assertEqual((ps[1]["scene_changed"], ps[1]["recoverable"], ps[1]["next"]), (False, True, "REQUERY"))
        self.assertFalse(self.process.answers[5]["result"]["isError"])

    def test_generous_schema_error_cap_still_stops_dispatched_loops(self):
        prog_call = ("angelo_scene_program", {
            "mode": "APPLY",
            "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}],
        })
        cap = v330_error_envelope.SCHEMA_ERROR_CAP
        err_val = {"error": "Bad parameter", "error_code": "VALIDATION", "scene_changed": False}
        status = self.run_calls([prog_call] * (cap + 2), [dict(err_val) for _ in range(cap + 2)])
        self.assertEqual(status, "interrupted")
        self.assertEqual(self.host.request_tool.call_count, cap + 1)
        self.assertIn("already ended", self.process.answers[-1]["result"]["content"][-1]["text"])

    def test_pre_stage_rejected_calls_get_generous_cap_and_close_on_overflow(self):
        cap = v330_error_envelope.SCHEMA_ERROR_CAP
        bad_pre = ("angelo_scene_program", {"mode": "APPLY", "operations": [{"kind": "creat_primitive", "parameters": {}}]})
        pre_status = self.run_calls([bad_pre] * (cap + 2), [])
        self.assertEqual(pre_status, "failed")
        self.host.request_tool.assert_not_called()
        ps = self.payloads()
        self.assertEqual((ps[0]["recoverable"], ps[0]["next"]), (True, "USE_KIND"))
        self.assertEqual((ps[cap]["recoverable"], ps[cap]["next"]), (False, "USER_ACTION"))
        self.assertIn("already ended", ps[-1]["error"])

    def test_successful_mutating_call_resets_schema_errors(self):
        prog_call = ("angelo_scene_program", {"mode": "APPLY", "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}]})
        err_val = {"error": "Bad parameter", "error_code": "VALIDATION", "scene_changed": False}
        ok_mut = {"success": True, "final": True, "status": "committed", "scene_changed": True}
        self.assertEqual(self.run_calls([prog_call] * 18, [dict(err_val)] * 8 + [dict(ok_mut)] + [dict(err_val)] * 8 + [dict(ok_mut)], reply="Done."), "completed")
        self.assertEqual(self.host.request_tool.call_count, 18)

    def test_readonly_call_does_not_reset_schema_errors(self):
        prog_call = ("angelo_scene_program", {"mode": "APPLY", "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}]})
        ro_call = ("angelo_query", {"queries": [{"kind": "SUMMARY"}]})
        err_val = {"error": "Bad parameter", "error_code": "VALIDATION", "scene_changed": False}
        ok_ro = {"ok": True, "read_only": True, "scene_changed": False, "results": []}
        cap = v330_error_envelope.SCHEMA_ERROR_CAP
        ro_status = self.run_calls([prog_call] * 8 + [ro_call] + [prog_call] * (cap - 6), [dict(err_val)] * 8 + [dict(ok_ro)] + [dict(err_val)] * (cap - 6))
        self.assertEqual(ro_status, "interrupted")
        self.assertEqual(self.host.request_tool.call_count, cap + 2)  # 8 errs + 1 ro + 5 errs (13th err closes)

    def test_pre_stage_non_schema_rejections_increment_failures_and_cap(self):
        bad_pre = ("angelo_scene_program", {"mode": "APPLY", "operations": [{"kind": "creat_primitive", "parameters": {}}]})
        non_schema_val = {"error": "Too many ops", "error_code": "LIMIT_EXCEEDED", "scene_changed": False, "rolled_back": False, "recoverable": False, "next": "USER_ACTION"}
        with mock.patch.object(v330_error_envelope, "build_direct_rejection", side_effect=lambda *a, **k: dict(non_schema_val)):
            rej_status = self.run_calls([bad_pre] * 5, [])
        self.assertEqual(rej_status, "failed")
        self.assertIn("repeated refused calls", self.payloads()[2]["error"])
        self.assertIn("already ended", self.payloads()[-1]["error"])

    def test_unsupported_non_schema_failure_keeps_tight_cap_and_staged_rollback_flag(self):
        prog_call = ("angelo_scene_program", {"mode": "APPLY", "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}]})
        err_unsup = {"error": "Staged program rolled back: unsupported native modifier op", "error_code": "UNSUPPORTED", "scene_changed": False, "partial_changes_possible": False}
        self.assertEqual(self.run_calls([prog_call] * 4, [dict(err_unsup) for _ in range(4)]), "interrupted")
        self.assertEqual(self.host.request_tool.call_count, 3)
        p0 = self.payloads()[0]
        self.assertEqual((p0["scene_changed"], p0["rolled_back"], p0["recoverable"], p0["next"]), (False, True, True, "SHIM_OK"))


class NodeTypeIntrospectionAndCatalogTests(unittest.TestCase):
    def test_query_spec_node_type_validation_and_gemini_safety(self):
        ok = query_tool_spec.validate_query("angelo_query", {"queries": [
            {"id": "nt1", "kind": "NODE_TYPE", "node_type": "ShaderNodeBsdfPrincipled"},
            {"id": "nt2", "kind": "NODE_TYPE", "node_types": ["GeometryNodeSetPosition", "GeometryNodeJoinGeometry"]},
            {"id": "nt3", "kind": "NODE_TYPE", "pattern": "ShaderNodeTex*", "family": "SHADER", "limit": 8},
        ]})
        self.assertEqual(len(ok["queries"]), 3)
        self.assertEqual(ok["queries"][0]["family"], "ALL")
        self.assertEqual(ok["queries"][0]["limit"], 16)
        self.assertEqual(ok["queries"][2]["limit"], 8)

        for bad in (
            {"queries": [{"kind": "NODE_TYPE", "node_type": "A", "node_types": ["B"]}]},
            {"queries": [{"kind": "NODE_TYPE", "node_types": []}]},
            {"queries": [{"kind": "NODE_TYPE", "node_types": ["N"] * 17}]},
            {"queries": [{"kind": "NODE_TYPE", "node_types": ["A", "A"]}]},
            {"queries": [{"kind": "NODE_TYPE", "family": "INVALID"}]},
            {"queries": [{"kind": "NODE_TYPE", "limit": 65}]},
            {"queries": [{"kind": "NODE_TYPE", "target": H1}]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError): query_tool_spec.validate_query("angelo_query", bad)
        tool = query_tool_spec.QUERY_TOOLS[0]
        self.assertLess(len(json.dumps(tool, separators=(",", ":"))), 5000)
        self.assertEqual(schema_dialects.gemini_safe_schema(tool["inputSchema"])["type"], "object")

    def test_live_mocked_bpy_node_type_introspection_and_cleanup_in_finally(self):
        fake_bpy = _FakeBpy({
            "ShaderNodeBsdfPrincipled": {
                "bl_label": "Principled BSDF",
                "inputs": [
                    _FakeNodeSocket("Base Color", "Base Color", "RGBA", (0.8, 0.8, 0.8, 1.0)),
                    _FakeNodeSocket("Roughness", "Roughness", "VALUE", 0.5),
                    _FakeNodeSocket("WeirdNan", "WeirdNan", "VALUE", float("nan")),
                ],
                "outputs": [_FakeNodeSocket("BSDF", "BSDF", "SHADER")],
                "rna_props": [
                    _FakeRnaProp("name", "STRING", "Principled"),  # Base prop: filtered
                    _FakeRnaProp("readonly_prop", "INT", 1, is_readonly=True),  # Readonly: filtered
                    _FakeRnaProp("distribution", "ENUM", "MULTI_GGX", enum_items=("GGX", "MULTI_GGX")),
                ],
            },
            "GeometryNodeSetPosition": {
                "bl_label": "Set Position",
                "inputs": [
                    _FakeNodeSocket("Geometry", "Geometry", "GEOMETRY", None),
                    _FakeNodeSocket("Offset", "Offset", "VECTOR", (0.0, 0.0, 0.0)),
                ],
                "outputs": [_FakeNodeSocket("Geometry", "Geometry", "GEOMETRY")],
                "rna_props": [],
            },
            "GeometryNodeJoinGeometry": {
                "bl_label": "Join Geometry",
                "inputs": [_FakeNodeSocket("Geometry", "Geometry", "GEOMETRY", None, is_multi_input=True)],
                "outputs": [_FakeNodeSocket("Geometry", "Geometry", "GEOMETRY")],
                "rna_props": [],
            },
            "ShaderNodeScript": {"bl_label": "Script", "inputs": [], "outputs": [], "rna_props": []},
            "EvilCustomAddonNode": {"bl_label": "Evil", "inputs": [], "outputs": [], "rna_props": [], "on_new": lambda: (_ for _ in ()).throw(AssertionError("MUST NOT INSTANTIATE"))},
            "ShaderNodeEvilPyAddon": {"bl_label": "EvilPy", "inputs": [], "outputs": [], "rna_props": [], "on_new": lambda: (_ for _ in ()).throw(AssertionError("MUST NOT INSTANTIATE"))},
            "ShaderNodeExplodes": {"bl_label": "Boom", "inputs": [], "outputs": [], "rna_props": [], "on_new": lambda: (_ for _ in ()).throw(ValueError("unexpected init crash"))},
        }, fail_on=("ShaderNodeMissingBroken",), py_subclasses=("ShaderNodeEvilPyAddon",))

        res = query_tool_ops.introspect_node_types(
            node_types=["ShaderNodeBsdfPrincipled", "GeometryNodeJoinGeometry", "ShaderNodeScript", "ShaderNodeMissingBroken",
                        "EvilCustomAddonNode", "ShaderNodeCustomGroup", "ShaderNodeEvilPyAddon", "ShaderNodeExplodes"],
            bpy_module=fake_bpy,
        )
        self.assertEqual(res["source"], "live_blender")
        self.assertEqual(fake_bpy._active_trees, [])
        self.assertEqual(len(fake_bpy.created_trees), len(fake_bpy.removed_trees))
        # Denied, custom third-party, abstract, and Python-defined custom nodes MUST NEVER be instantiated!
        for blocked in ("ShaderNodeScript", "EvilCustomAddonNode", "ShaderNodeCustomGroup", "ShaderNodeEvilPyAddon"):
            self.assertNotIn(blocked, fake_bpy.instantiated, blocked)
        by_id = {n["bl_idname"]: n for n in res["nodes"]}
        bsdf = by_id["ShaderNodeBsdfPrincipled"]
        self.assertEqual((bsdf["family"], bsdf["denied"], bsdf["generic_admitted"]), ("SHADER", False, True))
        self.assertEqual(bsdf["inputs"][0]["default_value"], [0.8, 0.8, 0.8, 1.0])
        self.assertIsNone(bsdf["inputs"][2]["default_value"])
        self.assertEqual(bsdf["properties"], [{"name": "distribution", "type": "ENUM", "default": "MULTI_GGX", "enum_items": ["GGX", "MULTI_GGX"]}])
        join_n = by_id["GeometryNodeJoinGeometry"]
        self.assertTrue(join_n["inputs"][0]["is_multi_input"])
        self.assertEqual((join_n["denied"], join_n["generic_admitted"]), (False, True))
        self.assertEqual((by_id["ShaderNodeScript"]["denied"], by_id["ShaderNodeScript"]["generic_admitted"]), (True, False))
        self.assertEqual(res["denied"], ["ShaderNodeScript"])
        self.assertEqual(res["unknown"], ["EvilCustomAddonNode", "ShaderNodeCustomGroup", "ShaderNodeEvilPyAddon"])
        self.assertEqual(res["missing"], ["ShaderNodeMissingBroken", "ShaderNodeExplodes"])
        pat_res = query_tool_ops.introspect_node_types(pattern="*Position*", family="GEOMETRY", bpy_module=fake_bpy)
        self.assertEqual([n["bl_idname"] for n in pat_res["nodes"]], ["GeometryNodeSetPosition"])
        self.assertEqual(fake_bpy._active_trees, [])

    def test_offline_fallback_and_angelo_query_execute_node_type(self):
        fake_sq = ModuleType("angelo_agent.scene_queries")
        fake_sq._main_thread = lambda: None
        fake_sq.document_epoch = lambda: EPOCH
        fake_sq.SceneQueryError = type("SceneQueryError", (RuntimeError,), {})
        window = SimpleNamespace(scene=SimpleNamespace(name="Scene", objects=[]), view_layer=SimpleNamespace())
        import angelo_agent as _pkg
        with mock.patch.dict(sys.modules, {"angelo_agent.scene_queries": fake_sq, "bpy": None}), \
             mock.patch.object(_pkg, "scene_queries", fake_sq, create=True):
            res = query_tool_ops.execute(window, {"queries": [
                {"id": "p", "kind": "NODE_TYPE", "node_type": "ShaderNodeBsdfPrincipled"},
                {"id": "g", "kind": "NODE_TYPE", "pattern": "*Noise*", "family": "SHADER"},
                {"id": "d", "kind": "NODE_TYPE", "node_types": ["GeometryNodeSetPosition", "GeometryNodeGroup", "CompositorNodeOutputFile"]},
            ]})
        self.assertTrue(res["ok"] and res["read_only"] and not res["scene_changed"])
        self.assertEqual(res["document_epoch"], EPOCH)
        by_id = {r["id"]: r["data"] for r in res["results"]}
        self.assertEqual(by_id["p"]["source"], "offline_fallback")
        bsdf = by_id["p"]["nodes"][0]
        self.assertEqual((bsdf["bl_idname"], bsdf["family"], bsdf["denied"], bsdf["generic_admitted"]),
                         ("ShaderNodeBsdfPrincipled", "SHADER", False, True))
        self.assertIn("Roughness", [s["name"] for s in bsdf["inputs"]])
        self.assertEqual(by_id["g"]["nodes"][0]["bl_idname"], "ShaderNodeTexNoise")
        d_map = {n["bl_idname"]: n for n in by_id["d"]["nodes"]}
        self.assertEqual((d_map["GeometryNodeSetPosition"]["denied"], d_map["GeometryNodeSetPosition"]["generic_admitted"]), (False, True))
        self.assertEqual((d_map["GeometryNodeGroup"]["denied"], d_map["GeometryNodeGroup"]["generic_admitted"]), (True, False))
        self.assertEqual((d_map["CompositorNodeOutputFile"]["denied"], d_map["CompositorNodeOutputFile"]["generic_admitted"]), (True, False))

    def test_catalog_search_scopes_tool_node_type_and_compact_family_index(self):
        props = v330_tools_registry.CATALOG_SEARCH_TOOL["inputSchema"]["properties"]
        self.assertEqual((props["scope"]["enum"], props["family_index"]["type"]), (["ACTION", "TOOL", "NODE_TYPE", "FEATURE"], "boolean"))
        self.assertEqual(v330_tools_registry.validate_v330_tool("angelo_action_catalog_search", {"query": "query", "scope": "TOOL"})["scope"], "TOOL")
        for bad in ({"scope": "BAD"}, {"family_index": "yes"}):
            with self.assertRaises(ValueError): v330_tools_registry.validate_v330_tool("angelo_action_catalog_search", bad)
        t_res = v330_tools_registry.execute_catalog_search({"query": "angelo_query", "scope": "TOOL", "limit": 3})
        self.assertTrue(t_res["ok"] and t_res["scope"] == "TOOL" and t_res["matches"][0]["name"] == "angelo_query")
        self.assertIn("queries", t_res["matches"][0]["parameters"])
        t_via_ux = agent_catalog_ux.search_action_catalog("angelo_measure", scope="TOOL", limit=2, include_schema=True)
        self.assertEqual(t_via_ux["matches"][0]["name"], "angelo_measure")
        self.assertIn("inputSchema", t_via_ux["matches"][0])
        with mock.patch.dict(sys.modules, {"bpy": None}):
            n_res = v330_tools_registry.execute_catalog_search({"query": "ShaderNodeBsdfPrincipled", "scope": "NODE_TYPE"})
            self.assertEqual((n_res["scope"], n_res["matches"][0]["bl_idname"]), ("NODE_TYPE", "ShaderNodeBsdfPrincipled"))
            self.assertEqual(agent_catalog_ux.search_action_catalog("Glare", category="COMPOSITOR", scope="NODE_TYPE", limit=4)["matches"][0]["bl_idname"], "CompositorNodeGlare")
            b_node = v330_tools_registry.execute_catalog_search({"queries": ["ShaderNodeBsdfPrincipled", "GeometryNodeSetPosition"], "scope": "NODE_TYPE"})
            self.assertTrue(b_node["batch"] and b_node["scope"] == "NODE_TYPE")
            self.assertEqual(b_node["results"]["GeometryNodeSetPosition"]["matches"][0]["bl_idname"], "GeometryNodeSetPosition")
        b_tool = v330_tools_registry.execute_catalog_search({"queries": ["angelo_query", "angelo_measure"], "scope": "TOOL", "limit": 2})
        self.assertTrue(b_tool["batch"] and b_tool["scope"] == "TOOL" and b_tool["results"]["angelo_query"]["matches"][0]["name"] == "angelo_query")
        fi = v330_tools_registry.execute_catalog_search({"family_index": True})
        self.assertTrue(fi["ok"] and fi["family_index"])
        self.assertLess(len(json.dumps(fi, separators=(",", ":")).encode("utf-8")), 2048)
        self.assertEqual((sum(d["count"] for d in fi["domains"]), fi["domain_count"], agent_catalog_ux.search_action_catalog(family_index=True)), (fi["total_actions"], 12, fi))
        from angelo_agent import external_mcp
        for payload in (t_res, n_res, b_tool, fi): self.assertIsInstance(external_mcp._catalog_summary_text(payload), str)


if __name__ == "__main__":
    unittest.main()
