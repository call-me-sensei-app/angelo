# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for v2.4.0 latency & token-usage optimizations (no Blender required).

Verifies:
- Lossless nullable-scalar compaction (anyOf, oneOf, type-elided string enums)
- Brace-grouped deferred tool lists never drop or invent tool names
- Fresh independent copies from every bounded static schema/catalog cache
- Monkeypatch and explicit invalidation safety (clear_caches, refresh_worker_count)
- Direct frozen-schema identifier expansion and indexed check validation equivalence
- Scoped RNA declaration memoization and path screening cache equivalence
- Static prefix digest stability across turns and capabilities_host runtime facts parity
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import copy
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "scripts/addons_core"), str(HERE)]

from angelo_agent import (  # noqa: E402
    action_catalog,
    cache_affinity,
    codex_reference,
    exact_fence,
    identifiers,
    plan_schema,
    read_only,
    rna_fields,
    rna_rules,
    schema_compaction,
    tool_specs,
    validation_spec,
    view_policy,
    view_scene_check,
)

try:
    import jsonschema
except ImportError:
    jsonschema = None


class LosslessCompactionTests(unittest.TestCase):
    def test_compact_nullable_scalars_handles_oneof_anyof_and_elided_enums(self):
        cases = [
            {"oneOf": [{"type": "integer", "minimum": 0, "maximum": 10}, {"type": "null"}]},
            {"oneOf": [{"type": "null"}, {"type": "number", "minimum": 0.5}]},
            {"oneOf": [{"enum": ["X", "Y", "Z"]}, {"type": "null"}]},
            {"anyOf": [{"enum": ["PIXEL", "OBJECT"]}, {"type": "null"}]},
            {"anyOf": [{"type": "boolean"}, {"type": "null"}]},
        ]
        samples = [None, True, False, -1, 0, 0.5, 5, 11, "X", "Z", "PIXEL", "OTHER", [], {}]
        for before in cases:
            with self.subTest(before=before):
                preserved = copy.deepcopy(before)
                after = schema_compaction.compact_nullable_scalars(before)
                self.assertEqual(before, preserved)
                self.assertLess(len(json.dumps(after, separators=(",", ":"))),
                                len(json.dumps(before, separators=(",", ":"))))
                if jsonschema is not None:
                    v_old = jsonschema.Draft202012Validator(before)
                    v_new = jsonschema.Draft202012Validator(after)
                    self.assertEqual([v_old.is_valid(s) for s in samples], [v_new.is_valid(s) for s in samples])

    def test_compact_nullable_scalars_preserves_patterns_containers_and_refs(self):
        unchanged = [
            {"oneOf": [{"type": "string", "pattern": "^scn:[a-f0-9]{32}:[0-9]+$"}, {"type": "null"}]},
            {"oneOf": [{"type": "array", "items": {"type": "number"}}, {"type": "null"}]},
            {"oneOf": [{"type": "object", "properties": {}}, {"type": "null"}]},
            {"oneOf": [{"$ref": "#/$defs/a"}, {"type": "null"}], "$defs": {"a": {"type": "string"}}},
        ]
        for schema in unchanged:
            with self.subTest(schema=schema):
                self.assertEqual(schema_compaction.compact_nullable_scalars(schema), schema)

    def test_compact_tool_list_expands_back_to_exact_allowed_names(self):
        def expand_grouped(text):
            names = []
            i = 0
            while i < len(text):
                brace = text.find("{", i)
                comma = text.find(",", i)
                if brace != -1 and (comma == -1 or brace < comma):
                    end = text.index("}", brace)
                    prefix = text[i:brace]
                    for part in text[brace + 1:end].split(","):
                        names.append(prefix + part)
                    i = end + 2 if end + 1 < len(text) and text[end + 1] == "," else end + 1
                elif comma != -1:
                    names.append(text[i:comma])
                    i = comma + 1
                else:
                    names.append(text[i:])
                    break
            return [n for n in names if n]

        samples = [
            sorted(plan_schema.DEFERRED_TOOLS),
            ["angelo_blend_file"],
            ["angelo_rig_hand_fist", "angelo_rig_hand_grab", "angelo_goal"],
            ["angelo_studio_catalog", "angelo_studio_generate", "angelo_web_check"],
        ]
        for names in samples:
            with self.subTest(count=len(names)):
                grouped = codex_reference._compact_tool_list(names)
                self.assertEqual(set(expand_grouped(grouped)), set(names))
                self.assertEqual(len(expand_grouped(grouped)), len(names))

    def test_factor_object_oneof_preserves_constraints_and_isolation(self):
        before = {
            "properties": {"mode": {"enum": ["A", "B"]}, "recipe": {"enum": ["r1", "r2"]}},
            "oneOf": [
                {"type": "object", "required": ["mode", "recipe", "x"], "additionalProperties": False,
                 "properties": {"mode": {"enum": ["A", "B"]}, "recipe": {"const": "r1"}, "x": {"type": "integer"}}},
                {"type": "object", "required": ["mode", "recipe", "y"], "additionalProperties": False,
                 "properties": {"mode": {"enum": ["A", "B"]}, "recipe": {"const": "r2"}, "y": {"type": "string"}}},
            ],
        }
        snapshot = copy.deepcopy(before)
        after = schema_compaction.factor_object_oneof(before)
        self.assertEqual(before, snapshot, "non-mutating factoring leaves caller input unchanged")
        self.assertEqual(after["type"], "object")
        self.assertEqual(set(after["required"]), {"mode", "recipe"})
        # Open vs mixed-key closed branches MUST NOT drop per-branch additionalProperties: False!
        for variant in after["oneOf"]:
            self.assertIs(variant["additionalProperties"], False)
            self.assertEqual(set(variant["required"]), {"x"} if variant["properties"]["recipe"] == {"const": "r1"} else {"y"})

        closed_uniform = {
            "properties": {"mode": {"enum": ["A", "B"]}, "kind": {"enum": ["k1", "k2"]}, "p": {}},
            "oneOf": [
                {"type": "object", "required": ["mode", "kind", "p"], "additionalProperties": False,
                 "properties": {"mode": {"enum": ["A", "B"]}, "kind": {"const": "k1"}, "p": {"type": "integer"}}},
                {"type": "object", "required": ["mode", "kind", "p"], "additionalProperties": False,
                 "properties": {"mode": {"enum": ["A", "B"]}, "kind": {"const": "k2"}, "p": {"type": "string"}}},
            ],
        }
        factored = schema_compaction.factor_object_oneof(copy.deepcopy(closed_uniform), mutate=True)
        self.assertIs(factored["additionalProperties"], False)
        self.assertEqual(factored["properties"]["mode"], {"enum": ["A", "B"]})
        self.assertLess(len(json.dumps(factored, separators=(",", ":"))),
                        len(json.dumps(closed_uniform, separators=(",", ":"))))
        if jsonschema is not None:
            v1 = jsonschema.Draft202012Validator(closed_uniform)
            v2 = jsonschema.Draft202012Validator(factored)
            samples = [
                {"mode": "A", "kind": "k1", "p": 1},
                {"mode": "B", "kind": "k2", "p": "ok"},
                {"mode": "A", "kind": "k1", "p": "wrong_type"},
                {"mode": "A", "kind": "k1", "p": 1, "extra": True},
                {"kind": "k1", "p": 1},
                "not_an_object",
            ]
            self.assertEqual([v1.is_valid(s) for s in samples], [v2.is_valid(s) for s in samples])

        scoped = {"oneOf": [{"$ref": "#/$defs/x", "type": "object", "required": ["a"]},
                            {"$ref": "#/$defs/y", "type": "object", "required": ["a"]}],
                  "$defs": {"x": {}, "y": {}}}
        self.assertEqual(schema_compaction.factor_object_oneof(scoped), scoped)


class CacheIsolationAndInvalidationTests(unittest.TestCase):
    def test_cached_tool_and_catalog_builders_return_independent_copies(self):
        first_codex = tool_specs.codex_tools(short_identifiers=True, defer=True)
        first_codex[1]["description"] = "MUTATED"
        first_codex[1]["inputSchema"]["properties"] = {}
        second_codex = tool_specs.codex_tools(short_identifiers=True, defer=True)
        self.assertNotEqual(second_codex[1]["description"], "MUTATED")
        self.assertTrue(second_codex[1]["inputSchema"]["properties"])

        first_dyn = tool_specs.dynamic_tools()
        first_dyn[0]["description"] = "MUTATED"
        second_dyn = tool_specs.dynamic_tools()
        self.assertNotEqual(second_dyn[0]["description"], "MUTATED")

        caps1 = action_catalog.action_capabilities()
        caps1["actions"].clear()
        caps2 = action_catalog.action_capabilities()
        self.assertEqual(len(caps2["actions"]), len(action_catalog.ACTION_SCHEMAS))

        idx1 = action_catalog.action_index()
        idx1["actions"].clear()
        self.assertEqual(len(action_catalog.action_index()["actions"]), len(action_catalog.ACTION_SCHEMAS))

        cat1 = action_catalog.catalog("transform")
        cat1["parameters"]["properties"] = {}
        self.assertTrue(action_catalog.catalog("transform")["parameters"]["properties"])

        look1 = plan_schema.lookup("ACTIONS", ["transform"])
        look1["actions"][0]["parameters"]["properties"] = {}
        look2 = plan_schema.lookup("ACTIONS", ["transform"])
        self.assertTrue(look2["actions"][0]["parameters"]["properties"])

    def test_caches_bypass_when_catalog_or_reference_globals_are_patched(self):
        # Prime caches first.
        baseline_codex = tool_specs.codex_tools(short_identifiers=True, defer=True)
        baseline_decls = codex_reference.code_mode_declarations(None, short_identifiers=True)

        reduced = [t for t in tool_specs.TOOLS if t["name"] == "angelo_view"]
        with patch.object(tool_specs, "TOOLS", reduced):
            patched_codex = tool_specs.codex_tools(short_identifiers=True, defer=True)
            patched_decls = codex_reference.code_mode_declarations(None, short_identifiers=True)
        self.assertEqual([t["name"] for t in patched_codex], ["angelo_view"])
        self.assertNotEqual(patched_decls, baseline_decls)
        self.assertIn("angelo_view(", patched_decls)
        self.assertNotIn("angelo_scene_program(", patched_decls)

        # Unpatched state matches baseline again.
        self.assertEqual(len(tool_specs.codex_tools(short_identifiers=True, defer=True)), len(baseline_codex))

    def test_clear_caches_empties_every_bounded_cache(self):
        tool_specs.codex_tools(short_identifiers=True, defer=True)
        tool_specs.dynamic_tools()
        codex_reference.program_reference(short_identifiers=True, plan=False)
        codex_reference.code_mode_declarations(None, short_identifiers=True)
        plan_schema.lookup("ACTIONS", ["transform"])
        action_catalog.action_capabilities()
        rna_rules.screen_path("render.engine")
        cache_affinity.prefix_parts({"baseInstructions": "hello"}, {"outputSchema": None})
        view_policy._mode_bits_cache = (("Fake", 1), 1)

        for mod in (tool_specs, codex_reference, plan_schema, action_catalog,
                    schema_compaction, rna_rules, cache_affinity, view_policy):
            mod.clear_caches()

        self.assertEqual(tool_specs._codex_tools_json.cache_info().currsize, 0)
        self.assertEqual(tool_specs._dynamic_tools_json.cache_info().currsize, 0)
        self.assertEqual(codex_reference._program_reference_cached.cache_info().currsize, 0)
        self.assertEqual(plan_schema._exact_json.cache_info().currsize, 0)
        self.assertEqual(action_catalog._action_capabilities_json.cache_info().currsize, 0)
        self.assertEqual(schema_compaction._compact_serialized.cache_info().currsize, 0)
        self.assertEqual(rna_rules._screen_path_valid.cache_info().currsize, 0)
        self.assertEqual(cache_affinity._digest_single_str.cache_info().currsize, 0)
        self.assertIsNone(view_policy._mode_bits_cache)


class FrozenExpansionAndIndexedValidationTests(unittest.TestCase):
    def test_expand_call_on_frozen_schemas_matches_thawed_expansion(self):
        h1 = "scn:" + "a" * 32 + ":1"
        h2 = "scn:" + "a" * 32 + ":2"
        rev1 = "1" * 64
        rev2 = "2" * 64
        table = identifiers.IdentifierTable("thread-1")
        obs = {"objects": [
            {"handle": h1, "object_revision": rev1},
            {"handle": h2, "object_revision": rev2},
        ]}
        table.compact(obs)
        table.observe(obs)
        short1 = table.short_handle(h1)
        short2 = table.short_handle(h2)
        args = {
            "mode": "APPLY",
            "operations": [
                {"kind": "transform", "target": short1, "parameters": {"location": [1, 2, 3]}},
                {"kind": "parent_set", "target": short1, "parameters": {"parent": short2}},
                {"kind": "property_set", "target": short1, "parameters": {"values": {"data.dof.focus_object": short2}}},
            ],
            "expected_checks": [
                {"kind": "parent", "target": short1, "expected": short2},
            ],
        }
        expanded = identifiers.expand_call("angelo_scene_program", args, table)
        self.assertEqual(expanded["operations"][0]["target"], h1)
        self.assertEqual(expanded["operations"][1]["parameters"]["parent"], h2)
        self.assertEqual(expanded["operations"][2]["parameters"]["values"]["data.dof.focus_object"], {"object": h2})
        self.assertEqual(expanded["expected_checks"][0]["target"], h1)
        self.assertEqual(expanded["expected_checks"][0]["expected"], h2)
        self.assertEqual({e["handle"] for e in expanded["write_set"]}, {h1})
        self.assertEqual({e["handle"] for e in expanded["read_set"]}, {h2})

    def test_validate_checks_indexed_variants_and_error_precedence(self):
        h1 = "scn:" + "b" * 32 + ":7"
        h2 = "scn:" + "b" * 32 + ":8"
        valid = [
            {"kind": "dimensions", "target": h1, "expected": [1, 2, 3]},
            {"kind": "modifier", "target": h1, "name": "Bevel", "type": "BEVEL", "values": {"segments": 2}},
            {"kind": "property", "target": h1, "values": {"data.dof.focus_object": h2}},
        ]
        checked = validation_spec.validate_checks(valid)
        self.assertEqual(len(checked), 3)
        self.assertEqual(checked[2]["values"]["data.dof.focus_object"], {"object": h2})

        with self.assertRaisesRegex(ValueError, "checks requires array"):
            validation_spec.validate_checks({})
        with self.assertRaisesRegex(ValueError, "1 to 32 items"):
            validation_spec.validate_checks([])
        with self.assertRaisesRegex(ValueError, "does not match"):
            validation_spec.validate_checks([{"kind": "unknown_kind", "target": h1}])
        with self.assertRaisesRegex(ValueError, "does not match"):
            validation_spec.validate_checks([{"kind": "modifier", "target": h1, "name": "M", "type": "NOPE", "values": {}}])
        # Property path screening error keeps its typed PropertyPathError precedence.
        with self.assertRaises(rna_rules.PropertyPathError) as ctx:
            validation_spec.validate_checks([{"kind": "property", "target": h1, "values": {"filepath": "/tmp/x"}}])
        self.assertEqual(ctx.exception.code, "FILE_PATH")

    def test_thawed_fast_path_preserves_nested_containers(self):
        source = {"a": [1, True, None, 2.5, "x", {"nested": [3, 4]}], "b": ()}
        frozen = read_only.frozen(source)
        thawed = read_only.thawed(frozen)
        self.assertEqual(thawed, {"a": [1, True, None, 2.5, "x", {"nested": [3, 4]}], "b": []})
        self.assertIs(type(thawed), dict)
        self.assertIs(type(thawed["a"]), list)
        self.assertIs(type(thawed["a"][-1]), dict)


class RnaAndRuntimeHelpersTests(unittest.TestCase):
    def test_declaration_memo_shares_within_span_without_exact_fence(self):
        calls = 0

        class FakeProp:
            def __init__(self, identifier):
                self.identifier = identifier

        class FakeRna:
            identifier = "FakeStruct"
            is_runtime = False

            @property
            def properties(self):
                nonlocal calls
                calls += 1
                return [FakeProp("x"), FakeProp("y")]

        rna = FakeRna()
        self.assertIsNone(exact_fence.current())
        with rna_fields.declaration_memo():
            self.assertIsNone(exact_fence.current(), "declaration_memo must never open exact_fence")
            d1 = rna_fields.property_declarations(rna)
            d2 = rna_fields.property_declarations(rna)
            self.assertIs(d1, d2)
            self.assertEqual(calls, 1)
        # After exiting the span, declarations are read fresh again.
        d3 = rna_fields.property_declarations(rna)
        self.assertEqual(calls, 2)
        self.assertEqual(set(d3), {"x", "y"})

    def test_screen_path_cache_preserves_valid_and_invalid_errors(self):
        rna_rules.clear_caches()
        self.assertEqual(rna_rules.screen_path("render.engine"), "render.engine")
        self.assertEqual(rna_rules.screen_path("render.engine"), "render.engine")
        self.assertEqual(rna_rules.screen_path("location", struct=True), "location")
        with self.assertRaises(rna_rules.PropertyPathError) as err1:
            rna_rules.screen_path("location", struct=False)
        self.assertEqual(err1.exception.code, "NOT_ALLOWED")
        with self.assertRaises(rna_rules.PropertyPathError) as err2:
            rna_rules.screen_path("location", struct="NODE")
        self.assertEqual(err2.exception.code, "NOT_ALLOWED")
        with self.assertRaises(rna_rules.PropertyPathError) as err3:
            rna_rules.screen_path("render.filepath")
        self.assertEqual(err3.exception.code, "FILE_PATH")

    def test_prefix_parts_is_byte_stable_across_calls(self):
        start = {
            "baseInstructions": "Static opening text",
            "dynamicTools": tool_specs.codex_tools(short_identifiers=True, defer=True),
            "model": "gpt-test",
            "modelProvider": "openai",
            "sandbox": "read-only",
            "approvalPolicy": "never",
        }
        turn = {"outputSchema": None}
        first = cache_affinity.prefix_parts(start, turn)
        second = cache_affinity.prefix_parts(dict(start), dict(turn))
        self.assertEqual(first, second)

    def test_capabilities_host_runtime_facts_matches_opensubdiv_flag(self):
        import angelo_agent
        for flag in (True, False):
            fake_bpy = types.SimpleNamespace(app=types.SimpleNamespace(
                build_options=types.SimpleNamespace(opensubdiv=flag)))
            with patch.dict(sys.modules, {"bpy": fake_bpy}):
                sys.modules.pop("angelo_agent.capabilities_host", None)
                if hasattr(angelo_agent, "capabilities_host"):
                    delattr(angelo_agent, "capabilities_host")
                from angelo_agent import capabilities_host
                facts = capabilities_host._runtime_facts()
            self.assertEqual(facts["runtime_features"], {"opensubdiv": flag})
            if flag:
                self.assertEqual(facts["unavailable_in_this_build"], [])
            else:
                self.assertEqual(facts["unavailable_in_this_build"], [
                    "modifier SUBSURF with nonzero levels",
                    "geometry node SUBDIVIDE_MESH with nonzero Level",
                ])
        sys.modules.pop("angelo_agent.capabilities_host", None)
        if hasattr(angelo_agent, "capabilities_host"):
            delattr(angelo_agent, "capabilities_host")

    def test_view_scene_check_lazy_names_match_eager_names(self):
        from array import array

        class FakeCollection:
            def __init__(self, rows):
                self._rows = rows

            def __len__(self):
                return len(self._rows)

            def __iter__(self):
                return iter(self._rows)

            def keys(self):
                return [r.name for r in self._rows]

            def foreach_get(self, attr, buf):
                idx = 0
                for row in self._rows:
                    val = getattr(row, attr)
                    if isinstance(val, (tuple, list)):
                        for v in val:
                            buf[idx] = v
                            idx += 1
                    else:
                        buf[idx] = val
                        idx += 1

        def make_data(rows):
            ns = {name: FakeCollection(()) for name in view_scene_check.COLLECTIONS}
            ns["objects"] = FakeCollection(rows)
            return types.SimpleNamespace(**ns)

        def row(name, uid, tx=0.0, hide=False):
            mat = [1.0, 0.0, 0.0, tx] + [0.0] * 12
            return types.SimpleNamespace(name=name, session_uid=uid, matrix_world=mat, hide_render=int(hide))

        d1 = make_data([row("A", 1), row("B", 2)])
        d_same = make_data([row("A", 1), row("B", 2)])
        d_move = make_data([row("A", 1, tx=2.0), row("B", 2)])
        d_add = make_data([row("A", 1), row("B", 2), row("C", 3)])

        def snapshot(data, with_names):
            b = view_scene_check._Budget()
            inv = view_scene_check._inventory(data, with_names=with_names)
            objs = view_scene_check._objects(data, None, False, b)
            return {"inventory": inv, "settings": {}, "objects": objs, "deep": {}, "complete": True}

        for label, d_after in (("unchanged", d_same), ("moved", d_move), ("added", d_add)):
            with self.subTest(case=label):
                eager = view_scene_check.compare(snapshot(d1, True), snapshot(d_after, True))
                lazy = view_scene_check.compare(snapshot(d1, True), snapshot(d_after, False), data=d_after)
                self.assertEqual(lazy, eager)
        removed = view_scene_check.compare(snapshot(d_add, True), snapshot(d1, True))
        removed_lazy = view_scene_check.compare(snapshot(d_add, True), snapshot(d1, False), data=d1)
        self.assertEqual(removed_lazy, removed)


class L8AuditHardeningTests(unittest.TestCase):
    """Regressions for v2.4.0 L8 audit items L8-01 through L8-15 and neon L8-01..L8-05."""

    def test_l8_01_compact_nullable_scalars_declines_oneof_with_null_in_enum(self):
        schema = {"oneOf": [{"enum": ["A", "B", None]}, {"type": "null"}]}
        compacted = schema_compaction.compact_nullable_scalars(schema)
        self.assertEqual(compacted, schema)
        if jsonschema is not None:
            v_old = jsonschema.Draft202012Validator(schema)
            v_new = jsonschema.Draft202012Validator(compacted)
            for sample in (None, "A", "B", "C"):
                self.assertEqual(v_old.is_valid(sample), v_new.is_valid(sample), sample)
        # anyOf with None in enum still compacts cleanly (None matches >=1 branch either way).
        any_schema = {"anyOf": [{"enum": ["A", None]}, {"type": "null"}]}
        self.assertEqual(schema_compaction.compact_nullable_scalars(any_schema), {"enum": ["A", None]})

    def test_l8_02_turn_context_delta_thread_safety_and_selected_state_delta(self):
        import concurrent.futures
        from angelo_agent import turn_context_delta as tcd

        tcd.clear()
        self.addCleanup(tcd.clear)

        def _snap(idx, selected_flags):
            objs = {}
            fallbacks = {}
            for i in range(tcd.MIN_DELTA_OBJECTS):
                h = f"scn:{'a' * 32}:{i + 1}"
                sel = bool(selected_flags[i])
                obj = types.SimpleNamespace(
                    name=f"Obj{i}", type="MESH", location=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0),
                    rotation_mode="XYZ", rotation_euler=(0.0, 0.0, 0.0), matrix_world=None,
                    dimensions=(1.0, 1.0, 1.0), parent=None, data=None, modifiers=(),
                    material_slots=(), mode="OBJECT",
                    select_get=lambda view_layer=None, _s=sel: _s,
                )
                disp, sig, fb = tcd._object_signature(obj)
                objs[h] = (disp, sig)
                fallbacks[h] = fb
            return {"scene_uid": 1, "epoch": "e1", "native_id": f"nat-{idx}",
                    "object_count": len(objs), "complete": True,
                    "objects": objs, "fallback_rows": fallbacks}

        # Selected state change must produce a modified delta entry (neon L8-05).
        s1 = _snap(1, [False] * tcd.MIN_DELTA_OBJECTS)
        tcd.commit("chat-sel", s1, native_id="nat-1")
        flags2 = [False] * tcd.MIN_DELTA_OBJECTS
        flags2[3] = True
        s2 = _snap(1, flags2)
        delta = tcd.plan("chat-sel", "nat-1", False, s2)
        self.assertIsNotNone(delta)
        self.assertIn(f"scn:{'a' * 32}:4", delta["modified"])

        # expand_to_full preserves selected=True and prioritizes selected rows.
        obs = {"objects": [], "truncated": False, "delta": True, "object_count": tcd.MIN_DELTA_OBJECTS}
        expanded = tcd.expand_to_full(obs, types.SimpleNamespace(_delta_snapshot=s2))
        self.assertTrue(expanded["objects"][0]["selected"])
        self.assertEqual(expanded["objects"][0]["name"], "Obj3")

        # Concurrent plan/commit/reset/clear across > MAX_SESSIONS sessions never races.
        def _worker(tid):
            for step in range(40):
                cid = f"chat-{(tid * 13 + step) % (tcd.MAX_SESSIONS + 10)}"
                snap = _snap(tid, [step % 2 == 0] * tcd.MIN_DELTA_OBJECTS)
                tcd.commit(cid, snap, native_id=f"nat-{tid}")
                tcd.plan(cid, f"nat-{tid}", False, snap)
                if step % 9 == 0:
                    tcd.reset(cid)
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            self.assertTrue(all(pool.map(_worker, range(6))))
        self.assertLessEqual(len(tcd._snapshots), tcd.MAX_SESSIONS)

    def test_l8_03_rna_fields_returns_mapping_proxy_yields_none_and_bypasses_falsy_id(self):
        prop = types.SimpleNamespace(identifier="x", type="FLOAT", is_runtime=False)
        rna_a = types.SimpleNamespace(identifier="TestStruct", is_runtime=False, properties=[prop])
        rna_anon1 = types.SimpleNamespace(identifier="", is_runtime=False, properties=[prop])
        prop2 = types.SimpleNamespace(identifier="y", type="FLOAT", is_runtime=False)
        rna_anon2 = types.SimpleNamespace(identifier="", is_runtime=False, properties=[prop2])

        with rna_fields.declaration_memo() as yielded:
            self.assertIsNone(yielded)
            decls = rna_fields.property_declarations(rna_a)
            self.assertIsInstance(decls, types.MappingProxyType)
            with self.assertRaises(TypeError):
                decls["mutated"] = None
            # Falsy identifier bypasses memo so distinct anonymous RNAs never collide.
            self.assertIn("x", rna_fields.property_declarations(rna_anon1))
            self.assertIn("y", rna_fields.property_declarations(rna_anon2))

    def test_l8_04_action_catalog_per_kind_replacement_and_epoch_invalidation(self):
        baseline = action_catalog.catalog("transform")
        self.assertIn("parameters", baseline)
        orig_schema = action_catalog.ACTION_SCHEMAS["transform"]
        replacement = copy.deepcopy(orig_schema)
        replacement["properties"]["sentinel_l8_04"] = {"type": "string"}
        try:
            action_catalog.ACTION_SCHEMAS["transform"] = replacement
            fresh = action_catalog.catalog("transform")
            self.assertIn("sentinel_l8_04", fresh["parameters"]["properties"])
            caps = action_catalog.action_capabilities()
            by_kind = {entry["kind"]: entry for entry in caps["actions"]}
            self.assertIn("sentinel_l8_04", by_kind["transform"]["parameters"]["properties"])
        finally:
            action_catalog.ACTION_SCHEMAS["transform"] = orig_schema
            action_catalog.clear_caches()
        self.assertNotIn("sentinel_l8_04", action_catalog.catalog("transform")["parameters"]["properties"])

    def test_l8_05_codex_plan_returns_fresh_independent_dicts(self):
        from angelo_agent import codex_plan
        out1 = codex_plan.output_schema()
        out1["properties"].clear()
        out2 = codex_plan.output_schema()
        self.assertIsNot(out1, out2)
        self.assertTrue(out2["properties"])
        ord1 = codex_plan.ordinary_schema()
        ord1["properties"].clear()
        ord2 = codex_plan.ordinary_schema()
        self.assertIsNot(ord1, ord2)
        self.assertTrue(ord2["properties"])
        codex_plan.clear_caches()
        self.assertEqual(codex_plan._documents.cache_info().currsize, 0)

    def test_l8_06_identifiers_and_scene_settings_clear_caches_and_unregister_list(self):
        from angelo_agent import scene_settings
        identifiers.clear_caches()
        self.assertIsNone(identifiers._FROZEN_REFS)
        frozen1 = identifiers._frozen_reference_schemas()
        self.assertIsNotNone(frozen1)
        # Replacing _reference_schemas() output auto-refreshes frozen schemas.
        custom = (({"custom": {"type": "string"}},), ({"custom": {"type": "string"}},))
        with patch.object(identifiers, "_reference_schemas", return_value=custom):
            frozen2 = identifiers._frozen_reference_schemas()
        self.assertEqual(set(frozen2[0][0]), {"custom"})
        identifiers.clear_caches()
        self.assertIsNone(identifiers._FROZEN_REFS)

        # scene_settings._GENERIC_GROUPS keyed by declaration_generation() and cleared by clear_caches().
        scene_settings._GENERIC_GROUPS = (1, (("render",), "RenderSettings", ("engine",)))
        scene_settings.clear_caches()
        self.assertIsNone(scene_settings._GENERIC_GROUPS)

        init_src = (HERE.parents[2] / "scripts/addons_core/angelo_agent/__init__.py").read_text(encoding="utf-8")
        self.assertIn('"identifiers"', init_src)
        self.assertIn('"scene_settings"', init_src)

    def test_l8_07_in_place_tool_mutation_and_refresh_worker_count_invalidation(self):
        from angelo_agent import claude_direct_schema, claude_plan_guidance, codex_plan
        tool_specs.codex_tools(short_identifiers=True, defer=True)
        codex_reference.program_reference(short_identifiers=True, plan=False)
        codex_reference.code_mode_declarations(None, short_identifiers=True)
        claude_direct_schema.tool_list()
        claude_plan_guidance.plan_parts(frozenset(tool_specs.TOOL_MAP))
        codex_plan.output_schema()

        # In-place mutation of a tool's description bypasses cached codex_tools & claude_direct_schema.
        target_tool = tool_specs.TOOL_MAP["angelo_view"]
        orig_desc = target_tool["description"]
        try:
            target_tool["description"] = "MUTATED_VIEW_DESC"
            ct = {t["name"]: t["description"] for t in tool_specs.codex_tools(short_identifiers=True, defer=True)}
            self.assertEqual(ct["angelo_view"], "MUTATED_VIEW_DESC")
        finally:
            target_tool["description"] = orig_desc

        # refresh_worker_count increments _CATALOG_EPOCH and clears dependent caches.
        epoch_before = tool_specs._CATALOG_EPOCH
        tool_specs.refresh_worker_count()
        self.assertGreater(tool_specs._CATALOG_EPOCH, epoch_before)
        self.assertEqual(codex_reference._program_reference_cached.cache_info().currsize, 0)
        self.assertEqual(claude_direct_schema._tools.cache_info().currsize, 0)
        self.assertEqual(claude_plan_guidance._lean_parts_cached.cache_info().currsize, 0)
        self.assertEqual(codex_plan._documents.cache_info().currsize, 0)

        # L8-14: include_scene_lines=False produces scene-independent declarations.
        decls_no_scene = codex_reference.code_mode_declarations(None, short_identifiers=True, include_scene_lines=False)
        self.assertIn("angelo_view(", decls_no_scene)

    def test_l8_08_to_l8_13_critical_safety_prose_present(self):
        tm = tool_specs.TOOL_MAP
        exec_desc = tm["angelo_execute_python"]["description"]
        self.assertIn("never hide external/destructive actions", exec_desc)
        self.assertIn("no unattended loops", exec_desc)
        self.assertIn("FRONT looks along +Y", tm["angelo_view"]["description"])
        self.assertIn("RENDER_REGION re-renders region", tm["angelo_job_start"]["description"])
        self.assertIn("finger weight behind knuckle", tm["angelo_rig_hand_inspect"]["description"])
        self.assertIn("[low,high] deg", tm["angelo_rig_hand_inspect"]["description"])
        self.assertIn("non-ALL requires node", tm["angelo_flow_run"]["description"])
        self.assertIn("world radius/radius_scale/tilt", tm["angelo_sculpt_batch"]["description"])
        self.assertIn("1-axis local symmetry", tm["angelo_sculpt_batch"]["description"])
        self.assertIn("not mutation authority", tm["angelo_scene_object"]["description"])
        self.assertIn("never reports added objects", tm["angelo_scene_delta"]["description"])
        self.assertIn("not an 'approved' flag", tm["angelo_memory_update"]["description"])
        self.assertIn("free camera at the image's viewpoint", tm["angelo_goal"]["description"])


if __name__ == "__main__":
    unittest.main()
