# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``detail_panels`` and ``detail_cables`` operations as declared for the shared typed-operation pattern
(``detail_ops``), without Blender: they register (Part E), their schemas are valid and their defaults validate,
every parameter is an operator property of ``angelo.detail_panels`` / ``angelo.detail_cables`` (read from
``detail_ui``'s source) whose default the schema and ``detail_spec`` agree on, and the checks pass on a good receipt
and fail, naming the fix, on each kind of bad one. Contract: doc/angelo/detail_kit.rst.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import copy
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
from angelo_agent import detail_ops, detail_spec, wrapped_ops  # noqa: E402

DEFAULTS = {"P": detail_spec.PANEL_DEFAULTS, "C": detail_spec.CABLE_DEFAULTS}


def _default(node):
    """An operator property's default: a literal, or P["key"] / C["key"] (detail_ui's aliases of the spec)."""
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in DEFAULTS:
        return DEFAULTS[node.value.id][ast.literal_eval(node.slice)]
    try:
        return ast.literal_eval(node)
    except ValueError:
        return None


def operator_properties(idname):
    tree = ast.parse((ADDON / "detail_ui.py").read_text(encoding="utf-8"))
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        names = {t.id: getattr(s.value, "value", None) for s in cls.body if isinstance(s, ast.Assign)
                 for t in s.targets if isinstance(t, ast.Name)}
        if names.get("bl_idname") != idname:
            continue
        return {item.target.id: {k.arg: _default(k.value) for k in item.annotation.keywords}
                for item in cls.body if isinstance(item, ast.AnnAssign) and isinstance(item.annotation, ast.Call)}
    raise AssertionError(idname)


def declaration(kind):
    return next(d for d in detail_ops.WRAPPED_OPS if d["kind"] == kind)


class DeclarationTests(unittest.TestCase):
    def test_they_register(self):
        operations = wrapped_ops.register(detail_ops.WRAPPED_OPS)
        self.assertEqual(sorted(operations), ["detail_cables", "detail_panels"])

    def test_schemas_are_valid_and_their_defaults_validate(self):
        if jsonschema is None:
            self.skipTest(required_skip("jsonschema"))
        for item in detail_ops.WRAPPED_OPS:
            schema = item["parameters"]
            jsonschema.Draft202012Validator.check_schema(schema)
            defaults = {name: spec["default"] for name, spec in schema["properties"].items()}
            jsonschema.validate(defaults, schema)

    def test_every_parameter_is_an_operator_property_with_the_same_default(self):
        for item in detail_ops.WRAPPED_OPS:
            properties = operator_properties(item["operator"])
            for name, spec in item["parameters"]["properties"].items():
                self.assertIn(item["map"][name], properties, (item["kind"], name))
                if name in detail_ops.JSON_PARAMETERS:
                    continue   # A list reaches the operator as JSON in a string.
                default = properties[item["map"][name]].get("default")
                if isinstance(default, (list, tuple)):
                    default = list(default)
                self.assertEqual(default, spec["default"], (item["kind"], name))

    def test_the_spec_takes_every_parameter(self):
        panels = declaration("detail_panels")["parameters"]["properties"]
        self.assertEqual(set(panels), set(detail_spec.PANEL_DEFAULTS))
        cables = set(declaration("detail_cables")["parameters"]["properties"])
        self.assertEqual(cables - {"anchors", "points", "surface", "system_name"}, set(detail_spec.CABLE_DEFAULTS))

    def test_the_mesh_is_never_written_but_by_selected(self):
        self.assertEqual(set(declaration("detail_panels")["mutates"]), {"modifiers", "mesh"})
        # Cables change the view layer's selection and active object (the new object), declared as the scene.
        self.assertEqual(set(declaration("detail_cables")["mutates"]), {"scene"})


def panel_snapshots(**changes):
    receipt = {"object": "Hull", "modifier": "Angelo Panels", "panels": 40, "greebles": 9, "chosen_faces": 6,
               "unchosen_faces": 4, "roles": {"base": 4, "floor": 40, "wall": 120, "top": 40, "greeble": 60},
               "panel_size": 0.25, "gap": 0.01, "depth": 0.03, "seed": 1, "mesh_unchanged": True,
               "bounds": [[-1, -1, -1], [1, 1, 1.05]], "source_bounds": [[-1, -1, -1], [1, 1, 1]]}
    receipt.update(changes)
    before = {"target": {"digest": "d", "modifiers": []}}
    after = {"target": {"digest": "d", "modifiers": [["Angelo Panels", "NODES"]]}, "detail": receipt}
    return before, after


def failed(checks):
    return [c["name"] for c in checks if not c["passed"]]


class PanelCheckTests(unittest.TestCase):
    def test_a_good_result_passes(self):
        self.assertEqual(failed(detail_ops.panel_checks({}, *panel_snapshots())), [])
        self.assertEqual(set(detail_ops.panel_receipt(panel_snapshots()[1])), {
            "object", "modifier", "panels", "greebles", "panel_size", "gap", "depth", "seed"})

    def test_each_fault_is_named(self):
        for changes, name in (({"panels": 0}, "panels_made"), ({"mesh_unchanged": False}, "mesh_unchanged"),
                              ({"roles": {"base": 3}}, "unchosen_faces_kept"),
                              ({"bounds": [[-1, -1, -1], [1, 1, 1.2]]}, "within_depth"),
                              ({"capped": True}, "within_limit")):
            self.assertIn(name, failed(detail_ops.panel_checks({}, *panel_snapshots(**changes))), changes)
        before, after = panel_snapshots()
        after["target"]["modifiers"].append(["Other", "NODES"])
        self.assertIn("one_modifier", failed(detail_ops.panel_checks({}, before, after)))


def cable_snapshots(**changes):
    receipt = {"object": "Cables", "style": "CABLE", "runs": 3, "expected_runs": 3, "anchors": ["A", "B"],
               "made_anchors": False, "spans": [10.0], "radius": 0.06, "spread": 0.3, "sag": 0.1, "rest": "FREE",
               "lengths": [10.3] * 3, "drops": [1.0, 0.8, 1.2],
               "ends": [[[0, 0.1, 3], [10, -0.1, 3]]] * 3, "positions": [[0, 0, 3], [10, 0, 3]]}
    receipt.update(changes)
    return {}, {"created": [{"name": "Cables", "type": "MESH", "modifiers": ["NODES"]}], "detail": receipt}


class CableCheckTests(unittest.TestCase):
    def test_a_good_result_passes(self):
        self.assertEqual(failed(detail_ops.cable_checks({"sag_variation": 0.3}, *cable_snapshots())), [])

    def test_each_fault_is_named(self):
        for changes, name in (({"runs": 2}, "every_run_made"), ({"drops": [2.5, 1.0, 1.0]}, "sag_kept"),
                              ({"ends": [[[0, 2, 3], [10, 0, 3]]] * 3}, "ends_at_anchors")):
            self.assertIn(name, failed(detail_ops.cable_checks({"sag_variation": 0.3}, *cable_snapshots(**changes))),
                          changes)

    def test_the_end_reach_does_not_grow_with_the_runs(self):
        # 15 spans x 64 cables once allowed ends 480 spreads away; the reach is the end disc plus four radii.
        far = [[[0, 1.0, 3], [10, 0, 3]]] * 3
        self.assertIn("ends_at_anchors", failed(detail_ops.cable_checks({}, *cable_snapshots(
            ends=far, expected_runs=960, runs=960, spans=[10.0] * 15))))

    def test_pipes_reach_their_row_of_spacings(self):
        row = [[[0, 1.0, 3], [10, -1.0, 3]]] * 3   # The outer pipes of five, 0.5 apart: 1.0 either side.
        snapshots = cable_snapshots(style="PIPE", count=5, spacing=0.5, spread=0.0, ends=row)
        self.assertNotIn("ends_at_anchors", failed(detail_ops.cable_checks({}, *snapshots)))
        snapshots = cable_snapshots(style="PIPE", count=5, spacing=0.1, spread=0.0, ends=row)
        self.assertIn("ends_at_anchors", failed(detail_ops.cable_checks({}, *snapshots)))

    def test_hugging_and_pipes_skip_what_they_change(self):
        names = [c["name"] for c in detail_ops.cable_checks({}, *cable_snapshots(rest="HUG"))]
        self.assertNotIn("ends_at_anchors", names)
        names = [c["name"] for c in detail_ops.cable_checks({}, *cable_snapshots(style="PIPE"))]
        self.assertNotIn("sag_kept", names)

    def test_a_snapshot_is_never_changed(self):
        before, after = cable_snapshots()
        kept = copy.deepcopy(after)
        detail_ops.cable_checks({}, before, after)
        self.assertEqual(after, kept)


if __name__ == "__main__":
    unittest.main()
