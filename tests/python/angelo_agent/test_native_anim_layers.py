# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation layers without Blender (doc/angelo/animation_layers.rst): ``angelo.anim_layer``'s parameters and their
cross-field rules (``anim_layers_spec``) with every parameter an operator property of the same default; the agent's
typed ``anim_layer`` program kind (``anim_structure_spec``): the feature guide's example validates and converts to the
same rules, its refusals, families and the ``nla`` layer checks it states; the validators' tables are read-only; the
rules checked before any write (``anim_layer_rules``: paths, merges, Merge All's plan) on stand-ins; the receipt; the
feature guide's entry, whose example matches no live-eval task, and the + menu's row. The evaluation, keying and merge
math is native and is measured in the app by test_blender_anim_layers, test_blender_anim_layer_rules (and the typed
route by test_blender_anim_layers_agent).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import sys
import unittest
from pathlib import Path

try:
    import jsonschema
except ImportError:  # CI installs it (run_host_tests --max-skips 0).
    jsonschema = None
from host_test_policy import required_skip  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import anim_layers_spec as spec, anim_structure_spec as structure  # noqa: E402
from angelo_agent import anim_layer_rules as rules  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402


def _literal(node):
    try:
        return ast.literal_eval(node)
    except ValueError:
        return None


def operator_properties(module, idname):
    """The operator's properties by parameter name: a property named apart from its parameter (``PROPERTY_OF``,
    for a name RNA reserves) is listed under the parameter, with its own name as ``identifier``."""
    tree = ast.parse((ADDON / module).read_text(encoding="utf-8"))
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        names = {t.id: _literal(s.value) for s in cls.body if isinstance(s, ast.Assign)
                 for t in s.targets if isinstance(t, ast.Name)}
        if names.get("bl_idname") != idname:
            continue
        parameter_of = {prop: parameter for parameter, prop in (names.get("PROPERTY_OF") or {}).items()}
        props = {}
        for item in cls.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.annotation, ast.Call):
                call = item.annotation
                kind = call.func.attr if isinstance(call.func, ast.Attribute) else call.func.id
                props[parameter_of.get(item.target.id, item.target.id)] = dict(
                    {k.arg: _literal(k.value) for k in call.keywords}, kind=kind, identifier=item.target.id)
        return props
    raise AssertionError("no operator %s in %s" % (idname, module))


def facts(*layers):
    return {"action": "ThingAction", "slot": "OBThing",
            "layers": [spec.layer_fact(*layer) for layer in layers]}


BASE = ("Base", "REPLACE", 1.0, False, False, False, 6, 12)


class SpecTests(unittest.TestCase):
    def test_add_defaults_to_offset_and_full_influence(self):
        params = spec.canonical({"operation": "ADD", "layer": "Wave"})
        self.assertEqual(params["mix_mode"], "OFFSET")
        self.assertEqual(params["influence"], -1)   # Kept: a new layer's influence is 1.

    def test_refusals(self):
        bad = {
            "unknown operation": {"operation": "BAKE"},
            "unknown field": {"operation": "ADD", "layer": "A", "colour": 1},
            "add without a name": {"operation": "ADD"},
            "set without a change": {"operation": "SET", "layer": "A"},
            "a field another operation owns": {"operation": "MOVE", "influence": 0.5},
            "cyclic without keys": {"operation": "ADD", "layer": "A", "cyclic": True},
            "a backwards range": {"operation": "MERGE_DOWN", "frame_range": [10, 1]},
            "a one-number range": {"operation": "MERGE_DOWN", "frame_range": [10]},
            "influence below -1 is not a keep": {"operation": "SET", "layer": "A", "influence": -0.5},
            "a list value for one index": {"operation": "SET", "layer": "A", "keys": [
                {"property": "location", "index": 0, "frames": [[1, [1, 2]]]}]},
            "a number for every index": {"operation": "SET", "layer": "A", "keys": [
                {"property": "location", "frames": [[1, 2.0]]}]},
            "uneven element counts": {"operation": "SET", "layer": "A", "keys": [
                {"property": "location", "frames": [[1, [1, 2, 3]], [2, [1, 2]]]}]},
            "a frame keyed twice": {"operation": "SET", "layer": "A", "keys": [
                {"property": "location", "index": 2, "frames": [[1, 1.0], [1, 2.0]]}]},
            "a layer for merge all": {"operation": "FLATTEN", "layer": "A"},
        }
        for name, raw in bad.items():
            with self.subTest(name), self.assertRaises(RefusalError):
                spec.canonical(raw)

    def test_expand_keys_by_element(self):
        channel = {"property": "scale", "frames": [[1, [1, 1, 1]], [12, [1.04, 1.06, 1.04]]]}
        self.assertEqual(spec.expand(channel), [(0, [(1.0, 1.0), (12.0, 1.04)]), (1, [(1.0, 1.0), (12.0, 1.06)]),
                                                (2, [(1.0, 1.0), (12.0, 1.04)])])
        self.assertEqual(spec.expand({"property": "location", "index": 2, "frames": [[3, 0.5]]}), [(2, [(3.0, 0.5)])])

    def test_the_validators_tables_are_read_only(self):
        for table in (spec.FIELDS, spec._DEFAULTS, rules.REASONS):
            with self.subTest(table=sorted(table)[:2]), self.assertRaises(TypeError):
                table["ADD"] = ()
        with self.assertRaises((TypeError, AttributeError)):
            spec.FIELDS["ADD"].append("layer")
        self.assertIsNot(spec.defaults(), spec.defaults())   # A copy each time, safe to fill in.

    def test_every_operation_lists_known_fields(self):
        for operation, fields in spec.FIELDS.items():
            self.assertIn(operation, spec.OPERATIONS)
            self.assertLessEqual(set(fields), set(spec.PARAMETERS["properties"]))


H = "scn:" + "a" * 32 + ":1"


def typed(parameters):
    from angelo_agent.action_catalog import validate_operation
    return validate_operation({"kind": "anim_layer", "target": H, "parameters": parameters})


class TypedKindTests(unittest.TestCase):
    """The ``anim_layer`` program kind (anim_structure_spec): the agent's route, typed and journaled."""

    def test_the_guide_example_validates_and_converts(self):
        from angelo_agent import feature_guide
        guide = next(item for item in feature_guide.GUIDES if item.id == "anim_layers")
        operation = typed(guide.examples[0]["operation"]["parameters"])
        raw = spec.typed_to_run(operation["parameters"])
        self.assertEqual(raw["keys"][0], {"property": 'pose.bones["Arm"].rotation_quaternion', "index": -1,
                                          "frames": [[1, [1, 0, 0, 0]], [30, [0.9962, 0.0872, 0, 0]]]})
        self.assertEqual((raw["influence"], raw.get("cyclic")), (0.85, None))
        self.assertEqual(spec.canonical(raw)["mix_mode"], "OFFSET")

    def test_the_guide_example_is_no_eval_task(self):
        """Model-visible text never hands the agent a live-eval task's answer (break-it M3 and S11, 2026-11-27): the
        guide's example keeps a margin from every layer-adding task's strength (the grader's tolerance is 0.02),
        keys none of its channels, and no task's prompt names its layer; no two-word phrase of a task's prompt is in
        the guide's text, its example or the kind's schemas."""
        import re
        import eval_anim_layer_tasks
        from angelo_agent import feature_guide
        guide = next(item for item in feature_guide.GUIDES if item.id == "anim_layers")
        example = guide.examples[0]["operation"]["parameters"]
        visible = " ".join([guide.what, guide.reach, guide.agent, guide.suggest, json.dumps(guide.examples),
                            json.dumps(spec.PARAMETERS), json.dumps(structure.ANIM_LAYER_SCHEMA),
                            json.dumps(structure.LAYER_CHECK_ROWS)])
        words = " %s " % " ".join(re.findall(r"[a-z0-9%]+", visible.lower()))
        for task in eval_anim_layer_tasks.build_anim_layer_tasks():
            check = task["result_checks"][0]
            if check["mode"] != "ADD":   # Merging and muting are the operations themselves, named in any guide.
                continue
            with self.subTest(task=task["id"]):
                self.assertGreaterEqual(abs(check["influence"] - example["influence"]), 0.1)
                for key in example["keys"]:
                    self.assertFalse(any(key["property"].startswith(c) or c.startswith(key["property"])
                                         for c in check["channels"]))
                self.assertNotIn(example["layer"].lower(), task["prompt"].lower())
                prompt = re.findall(r"[a-z0-9%]+", task["prompt"].lower())
                phrases = [" %s %s " % pair for pair in zip(prompt, prompt[1:])
                           if min(map(len, pair)) >= 2 and max(map(len, pair)) >= 4]
                self.assertEqual([phrase for phrase in phrases if phrase in words], [])

    def test_flags_and_nulls_convert(self):
        operation = typed({"operation": "SET", "layer": "Sway", "mute": True, "solo": False})
        self.assertEqual(spec.typed_to_run(operation["parameters"]),
                         {"operation": "SET", "layer": "Sway", "mute": "ON", "solo": "OFF"})
        moved = typed({"operation": "MOVE", "to_index": 0})["parameters"]
        self.assertEqual(spec.typed_to_run(moved), {"operation": "MOVE", "to_index": 0})

    def test_refusals(self):
        bad = {
            "add without a name": {"operation": "ADD"},
            "move without an index": {"operation": "MOVE", "layer": "A"},
            "set without a change": {"operation": "SET", "layer": "A"},
            "a field another operation owns": {"operation": "ADD", "layer": "A", "frame_range": [1, 10]},
            "cyclic without keys": {"operation": "ADD", "layer": "A", "cyclic": True},
            "a backwards range": {"operation": "MERGE_DOWN", "frame_range": [10, 1]},
            "a number for every index": {"operation": "SET", "layer": "A", "keys": [
                {"property": "location", "frames": [{"frame": 1, "value": 2.0}]}]},
            "an influence past one": {"operation": "SET", "layer": "A", "influence": 1.5},
            "an unknown mix mode": {"operation": "SET", "layer": "A", "mix_mode": "OVERLAY"},
            "a path with code": {"operation": "SET", "layer": "A", "keys": [
                {"property": "location; import os", "index": 0, "frames": [{"frame": 1, "value": 2.0}]}]},
        }
        for name, parameters in bad.items():
            with self.subTest(name), self.assertRaises((RefusalError, ValueError)):
                typed(parameters)

    def test_families_and_derived_checks(self):
        add = typed({"operation": "ADD", "layer": "Wave", "influence": 0.25, "mix_mode": "REPLACE"})
        self.assertEqual(structure.families(add), ["object", "animation"])
        self.assertEqual(structure.derived_checks(H, add), [{
            "kind": "nla", "target": H, "layers": [{"name": "Wave", "influence": 0.25, "mix_mode": "REPLACE"}],
            "active_layer": "Wave"}])
        renamed = typed({"operation": "SET", "layer": "Wave", "name": "Sway", "mute": True})
        self.assertEqual(structure.derived_checks(H, renamed)[0]["absent_layers"], ["Wave"])
        self.assertEqual(structure.derived_checks(H, typed({"operation": "REMOVE", "layer": "Wave"}))[0],
                         {"kind": "nla", "target": H, "absent_layers": ["Wave"]})
        self.assertEqual(structure.derived_checks(H, typed({"operation": "FLATTEN"})), [])
        self.assertEqual(structure.derived_checks(H, typed({"operation": "MOVE", "layer": "Wave", "to_index": 0})),
                         [{"kind": "nla", "target": H, "layers": [{"name": "Wave", "index": 0}]}])

    def test_the_operator_takes_every_parameter_with_its_default(self):
        props = operator_properties("anim_layers_ui.py", "angelo.anim_layer")
        self.assertEqual(set(spec.PARAMETERS["properties"]), set(props))
        # RNA reserves ``keys`` (test_native_reserved_property_names): the parameter rides on ``keys_json``.
        self.assertEqual(props["keys"]["identifier"], "keys_json")
        for name, schema in spec.PARAMETERS["properties"].items():
            prop = props[name]
            if name == "operation":
                self.assertEqual(prop["kind"], "EnumProperty")
                continue
            default = schema["default"]
            if isinstance(default, list):   # Arrays travel as JSON on a string property.
                self.assertEqual((prop["kind"], json.loads(prop["default"])), ("StringProperty", default))
            elif isinstance(default, str) and "enum" in schema:
                self.assertEqual((prop["kind"], prop["default"]), ("EnumProperty", default))
            elif isinstance(default, str):
                self.assertEqual(prop["kind"], "StringProperty")
                self.assertEqual(prop.get("default", ""), default)
            elif isinstance(default, bool):
                self.assertEqual((prop["kind"], prop["default"]), ("BoolProperty", default))
            else:
                self.assertEqual(prop["default"], default, name)

    @unittest.skipIf(jsonschema is None, required_skip("jsonschema is not installed"))
    def test_operator_schema_is_valid(self):
        jsonschema.Draft202012Validator.check_schema(spec.PARAMETERS)
        jsonschema.Draft202012Validator(spec.PARAMETERS).validate(dict(spec.defaults(), operation="ADD", layer="W"))


class _Layer:
    def __init__(self, name, influence=1.0, mute=False, solo=False, mix_mode="OFFSET"):
        self.name, self.influence, self.mute, self.solo = name, influence, mute, solo
        self.mix_mode, self.strips = mix_mode, ()


class _Curve:
    def __init__(self, data_path, array_index=0, mute=False, is_empty=False):
        self.data_path, self.array_index, self.mute, self.is_empty = data_path, array_index, mute, is_empty


class _Action:
    def __init__(self, *layers):
        self.layers = list(layers)


class RuleTests(unittest.TestCase):
    """``anim_layer_rules`` on stand-ins: what is refused before a write, by its reason."""

    def test_paths_split_at_their_leaf(self):
        self.assertEqual(rules._split('pose.bones["a.b"].scale'), ('pose.bones["a.b"]', "scale"))
        self.assertEqual(rules._split('["prop"]'), ("", '["prop"]'))
        self.assertEqual(rules._split('pose.bones["a"]["p"]'), ('pose.bones["a"]', '["p"]'))
        self.assertEqual(rules._segments('constraints["X"].target.location'), ["constraints", "target", "location"])

    def test_merge_down_reasons(self):
        base, muted, zero, top = _Layer("Base"), _Layer("M", mute=True), _Layer("Z", 0.0), _Layer("Top")
        self.assertEqual(rules.merge_down_reason(_Action(base, top), base)[0], "NOTHING_BELOW")
        self.assertEqual(rules.merge_down_reason(_Action(muted, top), top)[0], "LAYER_MUTED")
        self.assertEqual(rules.merge_down_reason(_Action(base, zero, top), top)[0], "LAYER_ZERO_INFLUENCE")
        self.assertIsNone(rules.merge_down_reason(_Action(base, top), top))

    def test_merge_all_plans_one_pass(self):
        base, a, muted, b = _Layer("Base"), _Layer("A"), _Layer("M", mute=True), _Layer("B", 0.5)
        refused, kept, playing = rules.flatten_plan(_Action(base, a, muted, b))
        self.assertIsNone(refused)
        self.assertEqual(([layer.name for layer in kept], [layer.name for layer in playing]),
                         (["M"], ["Base", "A", "B"]))
        self.assertEqual(rules.flatten_plan(_Action(base, _Layer("Z", 0.0), b))[0][0], "LAYER_ZERO_INFLUENCE")
        # The top playing layer at influence 0 too: merged away, its keys would go with it.
        self.assertEqual(rules.flatten_plan(_Action(base, b, _Layer("Z", 0.0)))[0][0], "LAYER_ZERO_INFLUENCE")
        self.assertEqual(rules.flatten_plan(_Action(base, _Layer("S", solo=True)))[0][0], "SOLO_SET")
        self.assertEqual(rules.flatten_plan(_Action(base, muted))[0][0], "ONE_PLAYING")

    def test_a_merge_covers_the_scene(self):
        class Scene:
            frame_start, frame_end = 1, 96
        for start, end in ((1, 24), (10, 96), (1, 95)):
            with self.subTest(range=(start, end)), self.assertRaises(RefusalError) as caught:
                rules.merge_pairs(_Action(), [], Scene, start, end, 1.0, True)
            self.assertEqual(rules.reason_of(caught.exception), "MERGE_RANGE_SHORT")
        rules.merge_pairs(_Action(), [], Scene, 0, 100, 1.0, True)   # Wider is fine.
        with self.assertRaises(RefusalError) as caught:
            rules.merge_pairs(_Action(), [], Scene, 1, 1000000, 0.1, True)
        self.assertEqual(rules.reason_of(caught.exception), "MERGE_TOO_MANY_SAMPLES")

    def test_sample_count_matches_the_native_frames(self):
        self.assertEqual(rules.sample_count(1, 24, 1.0), 24)
        self.assertEqual(rules.sample_count(1, 24, 0.25), 93)
        self.assertEqual(rules.sample_count(1, 10, 4.0), 4)   # 1, 5, 9 and the last frame, 10.

    def test_every_reason_has_a_shared_policy(self):
        from angelo_agent.refusal_codes import CODES
        self.assertLessEqual(set(rules.REASONS.values()), CODES)

    def test_quaternion_composition_guard_counts_only_playing_layers_and_anchors(self):
        path = "rotation_quaternion"
        written = {(path, i) for i in range(4)}
        half = _Layer("Half", influence=0.5, mix_mode="REPLACE")
        offset = _Layer("Loc", influence=1.0, mix_mode="OFFSET")
        live = [_Curve(path, 0)]
        muted = [_Curve(path, 0, mute=True)]
        empty = [_Curve(path, 0, is_empty=True)]
        loc = [_Curve("location", 0)]
        # A playing Offset holding a live rotation curve composes it.
        self.assertTrue(rules.layer_composes_quaternion(offset, half, path, live, written, [None] * 4, False))
        # Muted curve, empty curve, or Location-only curve does not compose the rotation.
        self.assertFalse(rules.layer_composes_quaternion(offset, half, path, muted, written, [None] * 4, False))
        self.assertFalse(rules.layer_composes_quaternion(offset, half, path, empty, written, [None] * 4, False))
        self.assertFalse(rules.layer_composes_quaternion(offset, half, path, loc, written, [None] * 4, False))
        # Soloed-out, muted, or zero-influence Offset does not compose even with a live curve.
        self.assertFalse(rules.layer_composes_quaternion(offset, half, path, live, written, [None] * 4, True))
        self.assertFalse(rules.layer_composes_quaternion(
            _Layer("Muted", mute=True, mix_mode="OFFSET"), half, path, live, written, [None] * 4, False))
        self.assertFalse(rules.layer_composes_quaternion(
            _Layer("Zero", influence=0.0, mix_mode="OFFSET"), half, path, live, written, [None] * 4, False))
        # A playing Location-only Offset that receives anchors WILL compose the rotation once anchored.
        self.assertTrue(rules.layer_composes_quaternion(
            offset, half, path, loc, written, [None, offset, offset, offset], False))
        # The edited Offset layer itself composes when writing into an unmuted curve, not if all written are muted.
        self.assertTrue(rules.layer_composes_quaternion(offset, offset, path, loc, written, [None] * 4, False))
        self.assertFalse(rules.layer_composes_quaternion(
            offset, offset, path, [_Curve(path, i, mute=True) for i in range(4)], written, [None] * 4, False))


class ReceiptTests(unittest.TestCase):
    def test_receipt_lists_layers_bottom_first(self):
        after = facts(BASE, ("Wave", "OFFSET", 0.3, False, False, True, 3, 6))
        receipt = spec.receipt({"operation": "ADD"}, after, None)
        self.assertEqual([layer["name"] for layer in receipt["layers"]], ["Base", "Wave"])


class ReachTests(unittest.TestCase):
    def test_feature_guide_entry(self):
        from angelo_agent import feature_guide
        guide = next(item for item in feature_guide.GUIDES if item.id == "anim_layers")
        self.assertEqual(guide.menu, ("anim_layers",))
        self.assertEqual(guide.requires, ("angelo.anim_layer",))
        self.assertTrue((ROOT / "doc/angelo" / (guide.doc + ".rst")).is_file())

    def test_plus_menu_row_in_the_rig_group(self):
        from angelo_agent import chat_destinations
        self.assertEqual(chat_destinations.PARENTS["anim_layers"], chat_destinations.RIG_GROUP)
        source = (ADDON / "anim_layers_ui.py").read_text(encoding="utf-8")
        self.assertIn('"anim_layers", MENU_LABEL, MENU_WHY, glyph="layers"', source)
        glyph_sources = ((ADDON / "chat_add_menu.py").read_text(encoding="utf-8")
                         + (ADDON / "w3_card_glyphs.py").read_text(encoding="utf-8"))
        self.assertIn('glyph == "layers"', glyph_sources)

    def test_layer_operator_declares_register_and_undo_without_double_push(self):
        tree = ast.parse((ADDON / "anim_layers_ui.py").read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "_LayerOperator")
        bl_opts = next(
            _literal(stmt.value) for stmt in cls.body
            if isinstance(stmt, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "bl_options" for t in stmt.targets)
        )
        self.assertEqual(bl_opts, {"REGISTER", "UNDO"})
        exec_fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "execute")
        called = {n.func.id for n in ast.walk(exec_fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertNotIn("_undo", called)


if __name__ == "__main__":
    unittest.main()
