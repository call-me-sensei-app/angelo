# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's Quick Helpers operations (``helpers_ops``), without Blender. Contract: doc/angelo/helpers.rst.

The declarations register through the shared typed-operation registry (``wrapped_ops.register``) and are listed in
``wrapped_op_modules``; each parameter is an operator property of ``helpers_ui`` with the same default (read from its
source, since ``bpy`` is absent); every default validates; ``objects`` is the JSON parameter. The checks pass on a
right result and fail, saying why, on a wrong one: an object left floating or moved sideways, sides not lined up,
uneven gaps, a mirror missing, doubled points or repeated faces left, new open edges.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import helpers_ops as ops, wrapped_op_modules, wrapped_op_params, wrapped_ops  # noqa: E402

UI = ROOT / "scripts/addons_core/angelo_agent/helpers_ui.py"


def operator_properties():
    """``{idname: {property: default}}`` from helpers_ui's operator classes (annotations), and the shared
    ``OBJECTS``/``ACTIVE`` properties' defaults."""
    tree = ast.parse(UI.read_text(encoding="utf-8"))
    shared = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            name = node.targets[0].id if isinstance(node.targets[0], ast.Name) else None
            if name in ("OBJECTS", "ACTIVE"):
                shared[name] = ""
    found = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        idname, props = None, {}
        for item in node.body:
            if isinstance(item, ast.Assign) and getattr(item.targets[0], "id", "") == "bl_idname":
                idname = item.value.value
            if isinstance(item, ast.AnnAssign):
                key = item.target.id
                if isinstance(item.annotation, ast.Name) and item.annotation.id in shared:
                    props[key] = shared[item.annotation.id]
                    continue
                default = next((kw.value for kw in item.annotation.keywords if kw.arg == "default"), None)
                if isinstance(default, ast.Attribute):   # spec.MERGE_DISTANCE
                    from angelo_agent import helpers_spec
                    props[key] = getattr(helpers_spec, default.attr)
                else:
                    props[key] = ast.literal_eval(default) if default is not None else None
        if idname:
            found[idname] = props
    return found


class DeclarationTests(unittest.TestCase):
    def test_listed_and_registers(self):
        self.assertIn("helpers_ops", wrapped_op_modules.MODULES)
        registered = wrapped_ops.register(ops.WRAPPED_OPS, job_kinds=set(), taken=set())
        self.assertEqual(set(registered), {"set_down", "line_up", "distribute", "mirror_across", "tidy_mesh"})

    def test_no_kind_is_already_typed(self):
        from angelo_agent.action_schemas import VALIDATED_OPERATIONS
        self.assertFalse({d["kind"] for d in ops.WRAPPED_OPS} & set(VALIDATED_OPERATIONS))

    def test_mirror_declares_the_object_and_its_mesh(self):
        mirror = next(d for d in ops.WRAPPED_OPS if d["kind"] == "mirror_across")
        self.assertEqual(mirror["creates"], {"object"})
        self.assertEqual(mirror["new_ids"], {"MESH"})

    def test_parameters_are_operator_properties_with_the_same_defaults(self):
        properties = operator_properties()
        for declaration in ops.WRAPPED_OPS:
            props = properties[declaration["operator"]]
            for parameter, prop in declaration["map"].items():
                with self.subTest(kind=declaration["kind"], parameter=parameter):
                    self.assertIn(prop, props)
                    schema = declaration["parameters"]["properties"][parameter]
                    if parameter in ops.JSON_PARAMETERS:
                        self.assertEqual(props[prop], "")
                    else:
                        self.assertEqual(schema["default"], props[prop])

    def test_every_parameter_has_a_default_and_handles_are_marked(self):
        for declaration in ops.WRAPPED_OPS:
            for name, schema in declaration["parameters"]["properties"].items():
                self.assertIn("default", schema, (declaration["kind"], name))
            self.assertEqual(declaration["parameters"]["properties"]["objects"]["items"]["handle"]["role"], "write")

    def test_object_arrays_match_the_operator_contract(self):
        self.assertEqual(operator_properties()["angelo.place_origin"]["objects"], "")
        for declaration in ops.WRAPPED_OPS:
            schema = declaration["parameters"]["properties"]["objects"]
            with self.subTest(kind=declaration["kind"]):
                self.assertEqual(schema["default"], [])
                self.assertEqual(wrapped_op_params.validate(schema, []), [])
                self.assertEqual(wrapped_op_params.validate(schema, ["Stand", "Pin", "Stand"]), ["Stand", "Pin", "Stand"])
                for value in (None, 2, "Stand", [False]):
                    with self.assertRaises(ValueError):
                        wrapped_op_params.validate(schema, value)


def item(low, high, location=None, mesh=None, modifiers=(), identity=1, **facts):
    return dict(box=[list(low), list(high)], location=list(location or low), modifiers=list(modifiers),
                mesh=mesh, identity=identity, **facts)


class CheckTests(unittest.TestCase):
    def test_set_down(self):
        before = {"objects": {"A": item((0, 0, 3), (1, 1, 4), (0.5, 0.5, 3))}}
        good = {"objects": {"A": item((0, 0, 1), (1, 1, 2), (0.5, 0.5, 1))}, "support": {"A": 1.0}}
        self.assertTrue(ops.set_down_checks({"origin_to_bottom": True}, before, good)[0]["passed"])
        floating = {"objects": {"A": item((0, 0, 1.2), (1, 1, 2.2), (0.5, 0.5, 1.2))}, "support": {"A": 1.0}}
        failed = ops.set_down_checks({}, before, floating)[0]
        self.assertFalse(failed["passed"])
        self.assertIn("1.2000", failed["detail"])
        sideways = {"objects": {"A": item((0, 0, 0), (1, 1, 1), (0.9, 0.5, 0))}, "support": {"A": None}}
        self.assertFalse(ops.set_down_checks({}, before, sideways)[0]["passed"])
        self.assertFalse(ops.set_down_checks({}, before, {"objects": good["objects"]})[0]["passed"])

    def test_aligns_the_requested_side_and_matching_rotation_or_scale(self):
        params = {"axis_x": True, "axis_y": False, "axis_z": False}
        target = item((-1, 0, 0), (1, 1, 1), identity=2, rotation=(0, 0, 1, 0), scale=(2, 3, 4))
        obj = item((-0.5, 3, 0), (0.5, 4, 1), rotation=(1, 0, 0, 0), scale=(1, 1, 1))
        before = {"objects": {"B": obj}, "target": target}
        after = {"objects": {"B": dict(obj)}, "target": target}
        self.assertTrue(ops.line_up_checks(params, before, after)[0]["passed"])
        after["objects"]["B"]["box"] = [(0, 3, 0), (1, 4, 1)]
        self.assertFalse(ops.line_up_checks(params, before, after)[0]["passed"])
        on_top = {"axis_x": False, "axis_y": False, "axis_z": True, "anchor": "MIN", "anchor_to": "MAX"}
        after["objects"]["B"] = item((0, 0, 1), (1, 1, 2), rotation=(1, 0, 0, 0), scale=(1, 1, 1))
        self.assertTrue(ops.line_up_checks(on_top, before, after)[0]["passed"])

        rotation_only = {"axis_x": False, "axis_y": False, "axis_z": False, "rotation": True}
        self.assertFalse(ops.line_up_checks(rotation_only, before, after)[0]["passed"])
        after["objects"]["B"]["rotation"] = (0, 0, -1, 0)  # Same rotation, opposite quaternion sign.
        self.assertTrue(ops.line_up_checks(rotation_only, before, after)[0]["passed"])
        self.assertFalse(ops.line_up_checks(dict(rotation_only, scale=True), before, after)[0]["passed"])
        after["objects"]["B"]["scale"] = target["scale"]
        self.assertTrue(ops.line_up_checks(dict(rotation_only, scale=True), before, after)[0]["passed"])

    def test_distribute(self):
        even = {"A": item((0, 0, 0), (1, 1, 1), identity=1), "B": item((2, 0, 0), (5, 1, 1), identity=2),
                "C": item((6, 0, 0), (6.5, 1, 1), identity=3)}
        before, after = {"objects": even}, {"objects": dict(even)}
        self.assertTrue(all(c["passed"] for c in ops.distribute_checks({}, before, after)))
        after["objects"]["C"] = item((7, 0, 0), (7.5, 1, 1), identity=3)
        self.assertFalse(all(c["passed"] for c in ops.distribute_checks({}, before, after)))

    def test_overfilled_distribution_checks_centers_and_order(self):
        before = {"objects": {"A": item((-3, 0, 0), (3, 1, 1), identity=1),
                              "B": item((0.8, 0, 0), (1.2, 1, 1), identity=2),
                              "C": item((1.4, 0, 0), (1.6, 1, 1), identity=3),
                              "D": item((-0.5, 0, 0), (6.5, 1, 1), identity=4)}}
        now = {"objects": dict(before["objects"], C=item((1.9, 0, 0), (2.1, 1, 1), identity=3))}
        checks = ops.distribute_checks({}, before, now)
        self.assertTrue(all(c["passed"] for c in checks))
        self.assertIn("center steps", checks[0]["detail"])
        now["objects"]["B"], now["objects"]["C"] = (
            dict(now["objects"]["C"], identity=2), dict(now["objects"]["B"], identity=3))
        self.assertFalse(all(c["passed"] for c in ops.distribute_checks({}, before, now)))

    def test_line_up_needs_a_mover_besides_the_fixed_target_and_its_ancestors(self):
        active = item((0, 0, 0), (1, 1, 1), identity=2, parent="Carrier")
        ancestor = item((2, 1, 1), (3, 2, 2), identity=3)
        before = {"objects": {"Target": active, "Carrier": ancestor}, "active": "Target", "target": active}
        for chosen in (["Target"], ["Carrier", "Target"]):
            checks = ops.line_up_checks({"objects": chosen}, before, before)
            self.assertFalse(any(check["passed"] for check in checks))
            self.assertIn("no independently moving objects", checks[0]["detail"])

    def test_live_mirror_requires_the_requested_plane_and_axis(self):
        plane = {"point": (0, 0, 0)}
        original = item((0, 0, 0), (1, 1, 1))
        before = {"objects": {"A": original}, "mirror_plane": plane}
        after = {"objects": {"A": dict(original, modifiers=[
            {"identity": "new", "type": "MIRROR", "axis": "Y", "plane": plane}])}}
        self.assertTrue(ops.mirror_across_checks({"axis": "Y"}, before, after)[0]["passed"])
        self.assertFalse(ops.mirror_across_checks({"axis": "X"}, before, after)[0]["passed"])
        self.assertFalse(ops.mirror_across_checks({}, before, before)[0]["passed"])

    def test_copy_requires_one_distinct_reflected_mesh_per_source(self):
        row = {"type": "MESH", "base": {"vertices": 2, "faces": 0}, "open_edges": 1, "uv_maps": []}
        topology = {"determinant": 1, "keys": {}, "uv_maps": [], "faces": [], "edges": [[0, 1]]}
        a = dict(topology, identity=1, mesh=11, points=[(0.2, 0, 1), (1, 0.1, 0)])
        b = dict(topology, identity=2, mesh=12, points=[(3, 2, 1), (2, 1, 0)])
        before = {"objects": {"A": {"digest": "a"}, "B": {"digest": "b"}}, "mirror_cursor": (0.5, 0, 0),
                  "target": dict(row, name="A"), "handles": {"B": dict(row, name="B")},
                  "created": [], "mirror_selection": ["A", "B"], "mirror_geometry": {"A": a, "B": b}}
        params = {"method": "COPY", "centre": "CURSOR", "axis": "X", "objects": ["A", "B"]}
        copy_a = dict(a, identity=3, mesh=13, determinant=1, points=[(0.8, 0, 1), (0, 0.1, 0)])
        copy_b = dict(b, identity=4, mesh=14, determinant=1, points=[(-2, 2, 1), (-1, 1, 0)])
        after = dict(before, created=[dict(row, name="One"), dict(row, name="Two")],
                     mirror_geometry=dict(before["mirror_geometry"], One=copy_a, Two=copy_b))
        self.assertTrue(all(c["passed"] for c in ops.mirror_across_checks(params, before, after)))
        self.assertTrue(all(c["passed"] for c in ops.mirror_across_checks(dict(params, objects=[]), before, after)))
        unknown_selection = dict(before, mirror_selection=[])
        self.assertFalse(any(c["passed"] for c in ops.mirror_across_checks(
            dict(params, objects=[]), unknown_selection, after)))
        self.assertFalse(any(c["passed"] for c in ops.mirror_across_checks(params, before,
                                                                          dict(after, created=after["created"][:1]))))
        copy_b["mesh"] = copy_a["mesh"]
        self.assertFalse(any(c["passed"] for c in ops.mirror_across_checks(params, before, after)))
        copy_b["mesh"] = 14
        copy_b["points"] = a["points"]
        self.assertEqual([c["passed"] for c in ops.mirror_across_checks(params, before, after)], [True, False])

    def test_tidy_checks_eligible_defects_and_evidence_of_each_enabled_step(self):
        def mesh(points, faces, open_edges=0, doubled=0, repeated=0):
            return {"identity": 7, "points": points, "faces": faces, "open_edges": open_edges, "doubled_points": doubled,
                    "repeated_faces": repeated, "degenerate_parts": 0, "straight_points": 0, "flipped_faces": 0,
                    "surface": ([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])}
        before = {"objects": {"M": item((0, 0, 0), (1, 1, 1), mesh=mesh(24, 7, 24, 16, 1))}}
        good = {"objects": {"M": item((0, 0, 0), (1, 1, 1), mesh=mesh(8, 6))}}
        self.assertTrue(ops.tidy_mesh_checks({}, before, good)[0]["passed"])
        replaced = {"objects": {"M": dict(good["objects"]["M"], mesh=dict(mesh(8, 6), identity=8))}}
        check = ops.tidy_mesh_checks({}, before, replaced)[0]
        self.assertFalse(check["passed"])
        self.assertIn("mesh identity", check["detail"])
        no_surface = dict(good["objects"]["M"]["mesh"], surface=None)
        self.assertFalse(ops.tidy_mesh_checks({}, before,
                                             {"objects": {"M": dict(good["objects"]["M"], mesh=no_surface)}}
                                             )[0]["passed"])
        self.assertFalse(ops.tidy_mesh_checks({"loose": True}, before, good)[0]["passed"])
        left = {"objects": {"M": item((0, 0, 0), (1, 1, 1), mesh=mesh(12, 6, 30, 4, 0))}}
        check = ops.tidy_mesh_checks({}, before, left)[0]
        self.assertFalse(check["passed"])
        self.assertIn("doubled points: 4", check["detail"])
        self.assertIn("open edges 24 -> 30", check["detail"])
        self.assertTrue(ops.tidy_mesh_checks({"merge": False}, before,
                                             {"objects": {"M": item((0, 0, 0), (1, 1, 1), mesh=mesh(24, 6, 24, 16))}}
                                             )[0]["passed"])

    def test_every_check_fails_a_deleted_or_replaced_requested_identity_under_its_own_name(self):
        a, b = item((0, 0, 0), (1, 1, 1), identity=1), item((1, 1, 1), (2, 2, 2), identity=2)
        before = {"objects": {"A": a, "B": b}}
        for now in ({"B": b}, {"B": b, "A": dict(a, identity=3)}):
            after = {"objects": now}
            for fn in (ops.set_down_checks, ops.distribute_checks, ops.line_up_checks, ops.mirror_across_checks,
                       ops.tidy_mesh_checks):
                with self.subTest(check=fn.__name__, replaced="A" in now):
                    checks = fn({"objects": ["A", "B"]}, before, after)
                    self.assertEqual([c["name"].rsplit(":", 1)[-1] for c in checks], ["A", "B"])
                    self.assertFalse(checks[0]["passed"])
                    self.assertIn("identity changed", checks[0]["detail"])


    def test_tidy_without_mesh_evidence_fails_with_its_reason(self):
        """A tidied object with no mesh snapshot (not a mesh, or not read) is unproven: it fails, never crashes."""
        before = {"objects": {"Empty": dict(item((0, 0, 0), (1, 1, 1), identity=1), mesh=None)}}
        for after_mesh in (None, {"points": 8, "faces": 6, "open_edges": 0}):
            after = {"objects": {"Empty": dict(item((0, 0, 0), (1, 1, 1), identity=1), mesh=after_mesh)}}
            (check,) = ops.tidy_mesh_checks({"objects": ["Empty"]}, before, after)
            self.assertFalse(check["passed"])
            self.assertIn("no mesh measured", check["detail"])

    def test_copy_matching_backtracks_when_sources_share_candidates(self):
        """Indistinguishable mirrored copies require revisiting a source's candidate list during augmenting-path DFS."""
        candidates = {"A": ["One", "Two"], "B": ["One"]}
        assigned = {}
        self.assertTrue(ops._assign_copy("A", set(), candidates, assigned))
        self.assertTrue(ops._assign_copy("B", set(), candidates, assigned))
        self.assertEqual(assigned, {"One": "B", "Two": "A"})


if __name__ == "__main__":
    unittest.main()
