# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's bevel_edit operation as declared for the typed-operation pattern (bevel_edit_ops), without Blender.

Covered: the declaration against the pattern and against the native operator's own properties (read from
``editmesh_bevel_edit.cc``'s RNA definitions: names, defaults and ranges); the shared registry; the feature guide's
example; the + menu row in the Model group; the checks on both actions with each failure (nothing found, a refused
group, new non-manifold edges, corners off their supports, a silhouette moved past the bevel's width) on facts of
different sizes, so no check fits one mesh; and the receipt.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import copy
import math
import re
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import bevel_edit_ops as ops  # noqa: E402
import wrapped_op_contract as contract  # noqa: E402

OPERATOR_SOURCE = ROOT / "source/blender/editors/mesh/editmesh_bevel_edit.cc"


def native_properties():
    """{name: {"kind", "default", "min", "max"}} of MESH_OT_bevel_edit, from its RNA definitions."""
    text = OPERATOR_SOURCE.read_text(encoding="utf-8")
    body = text[text.index("void MESH_OT_bevel_edit("):]
    body = body[:body.index("\n}\n")]
    common = text[re.search(r"^(?:static )?void bevel_edit_common_props\(", text, re.M).start():]   # Shared with Select Bevels.
    body += common[:common.index("\n}\n")]
    props = {}
    pattern = re.compile(r"RNA_def_(float_distance|float|int|boolean|enum)\(ot->srna,\s*\"(\w+)\",\s*([^,;()]+),"
                         r"(?:\s*([^,;()]+),\s*([^,;()]+),)?", re.S)
    # The angle (RNA_def_float_rotation: its default is set apart, in degrees through DEG2RADF).
    rotation = re.search(r'RNA_def_float_rotation\(ot->srna,\s*"(\w+)",\s*0,\s*nullptr,\s*DEG2RADF\(([\d.]+)f\),'
                         r'\s*DEG2RADF\(([\d.]+)f\)', body, re.S)
    default = re.search(r"RNA_def_property_float_default\(\w+, DEG2RADF\(([\d.]+)f\)\)", body)
    if rotation and default:
        props[rotation.group(1)] = {"kind": "float", "default": math.radians(float(default.group(1))),
                                    "min": math.radians(float(rotation.group(2))),
                                    "max": math.radians(float(rotation.group(3)))}
    for kind, name, a, b, c in pattern.findall(body):
        value = lambda s: float(s.strip().rstrip("f")) if s and re.fullmatch(r"\s*-?[\d.e]+f?\s*", s) else None
        if kind == "boolean":
            props[name] = {"kind": kind, "default": a.strip() == "true"}
        elif kind == "enum":
            props[name] = {"kind": kind}
        else:
            props[name] = {"kind": kind, "default": value(a), "min": value(b), "max": value(c)}
    return props


def facts(action="REBUILD", strips=12, refused=0, nm=(0, 0), plane=0.0, width=0.1, deviation=0.0, size=3.46,
          faces=(98, 146), made=72, sharp=12):
    return {"action": action, "strips": strips, "groups": 1 if strips else 0, "groups_refused": refused,
            "sharp_edges": sharp, "faces_before": faces[0], "faces_after": faces[1], "faces_made": made,
            "non_manifold_before": nm[0], "non_manifold_after": nm[1], "max_plane_error": plane, "max_move": width,
            "measured_width": width, "measured_segments": 3, "measured_profile": 0.5,
            "deviation_max_of_size": deviation / size, "size": size, "milliseconds": 2.5}


def run(parameters, after_facts):
    return ops.bevel_edit_checks(parameters, {"target": {}}, {"target": {"bevel_edit": after_facts}})


def failed(checks):
    return sorted(c["name"] for c in checks if not c["passed"])


class Declaration(unittest.TestCase):
    def test_parameters_match_the_native_operator(self):
        (declaration,) = ops.WRAPPED_OPS
        props = native_properties()
        self.assertEqual(declaration["operator"], "mesh.bevel_edit")
        for name, prop_name in declaration["map"].items():
            with self.subTest(parameter=name):
                self.assertIn(prop_name, props, "no RNA property %s" % prop_name)
                spec, prop = ops.PARAMETERS["properties"][name], props[prop_name]
                if prop["kind"] == "enum":
                    self.assertEqual(spec["enum"], ["REBUILD", "REMOVE", "SOFTEN"])
                    continue
                self.assertAlmostEqual(spec["default"], prop["default"], places=5)
                if prop.get("min") is not None:
                    self.assertGreaterEqual(spec["minimum"] + 1e-6, prop["min"])
                if prop.get("max") is not None:
                    self.assertLessEqual(spec["maximum"] - 1e-6, prop["max"])
        self.assertEqual(
            (declaration["kind"], declaration["mutates"], declaration["creates"], declaration["mode"]),
            ("bevel_edit", {"mesh", "object", "properties", "modifiers"}, None, "OBJECT"))

    def test_plain_data_and_a_valid_schema(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/bevel_edit_ops.py").read_text(encoding="utf-8")
        self.assertNotRegex(source, r"(?m)^\s*(import|from)\s", "bevel_edit_ops stays plain data")
        if contract.jsonschema is None:
            self.skipTest(contract.required_skip("jsonschema is not installed (CI installs it)"))
        schema = ops.PARAMETERS
        contract.jsonschema.Draft202012Validator.check_schema(schema)
        contract.jsonschema.validate({k: v["default"] for k, v in schema["properties"].items()}, schema)

    def test_the_shared_registry_registers_it(self):
        from angelo_agent import wrapped_ops
        contract.check_registered(self, ops.WRAPPED_OPS[0])
        self.assertIsNone(wrapped_ops.admit("bevel_edit", {"faces": 1000}, {"action": "REMOVE"}))

    def test_the_guide_example_calls_the_operator_as_declared(self):
        contract.check_guide_examples(self, ops.WRAPPED_OPS[0])

    def test_the_menu_row_is_a_member_of_the_model_group(self):
        from angelo_agent import chat_destinations as cd
        self.assertEqual(cd.PARENTS.get("bevel_edit"), cd.MODEL_GROUP)
        self.assertNotIn("bevel_edit", cd.TOP_LEVEL)


class Checks(unittest.TestCase):
    def test_good_results_pass_at_several_sizes(self):
        for size, width in ((3.46, 0.1), (0.05, 0.002), (40.0, 1.5)):
            with self.subTest(size=size):
                self.assertEqual(failed(run({"action": "REBUILD", "segments": 4},
                                            facts(size=size, width=width, deviation=0.4 * width))), [])
                self.assertEqual(failed(run({"action": "REMOVE"},
                                            facts("REMOVE", size=size, width=width, deviation=0.29 * width,
                                                  faces=(98, 6), made=0))), [])

    def test_each_failure_is_named(self):
        cases = (
            (facts(strips=0, made=0), {"bevels_found", "bevels_rebuilt"}),
            (facts(refused=1), {"none_left_unedited"}),
            (facts(nm=(0, 4)), {"stays_manifold"}),
            (facts(plane=0.01), {"supports_kept_flat"}),
            (facts(deviation=0.3), {"silhouette_within_bevel"}),
        )
        for bad, expected in cases:
            with self.subTest(expected=sorted(expected)):
                self.assertEqual(set(failed(run({"action": "REBUILD"}, bad))), expected)

    def test_a_wider_new_width_may_move_the_surface_further(self):
        moved = facts(width=0.1, deviation=0.25)
        self.assertIn("silhouette_within_bevel", failed(run({"action": "REBUILD"}, moved)))
        self.assertEqual(failed(run({"action": "REBUILD", "width": 0.3}, moved)), [])

    def test_remove_must_remove_faces_and_restore_edges(self):
        self.assertEqual(set(failed(run({"action": "REMOVE"}, facts("REMOVE", faces=(98, 98), sharp=0)))),
                         {"faces_removed", "edges_restored"})

    def test_checks_never_write(self):
        args = ({"action": "REBUILD"}, {"target": {}}, {"target": {"bevel_edit": facts()}})
        frozen = copy.deepcopy(args)
        ops.bevel_edit_checks(*args)
        ops.bevel_edit_receipt(args[2])
        self.assertEqual(args, frozen)


class Soften(unittest.TestCase):
    def soften_facts(self, edges=12, width=0.05, deviation=0.02, nm=(0, 0)):
        f = facts("SOFTEN", strips=0, width=width, deviation=deviation, nm=nm, faces=(6, 6), made=92, sharp=0)
        f["softened_edges"] = edges
        return f

    def test_a_softened_box_passes_at_any_width(self):
        for width in (0.05, 0.001, 2.0):
            with self.subTest(width=width):
                self.assertEqual(failed(run({"action": "SOFTEN", "width": width},
                                            self.soften_facts(width=width, deviation=0.4 * width))), [])

    def test_soften_failures(self):
        self.assertEqual(failed(run({"action": "SOFTEN"}, self.soften_facts(edges=0))), ["edges_softened"])
        self.assertEqual(failed(run({"action": "SOFTEN"}, self.soften_facts(nm=(0, 2)))), ["stays_manifold"])
        self.assertEqual(failed(run({"action": "SOFTEN", "width": 0.05}, self.soften_facts(deviation=0.2))),
                         ["silhouette_within_bevel"])

    def test_partial_soften_receipt_distinguishes_protected_edges(self):
        from angelo_agent.bevel_edit_ops import bevel_edit_receipt

        for edges, protected in ((9, 3), (15, 5)):
            with self.subTest(softened=edges, protected=protected):
                facts = self.soften_facts(edges=edges) | {"refused_vertex_parent": protected}
                self.assertEqual(failed(run({"action": "SOFTEN"}, facts)), ["none_left_unedited"])
                self.assertEqual(bevel_edit_receipt({"target": {"bevel_edit": facts}})["refused_vertex_parent"],
                                 protected)


class CardLogic(unittest.TestCase):
    """The card's words and steps (bevel_edit_logic): no Blender."""

    def setUp(self):
        from angelo_agent import bevel_edit_logic
        self.logic = bevel_edit_logic

    def test_widths_parse_with_and_without_units(self):
        parse = self.logic.parse_width
        cases = {"5 cm": 0.05, "2mm": 0.002, "0.002": 0.002, "0,5": 0.5, "3 in": 0.0762, "1 ft": 0.3048,
                 " 12  mm ": 0.012, "1e-3": 0.001}
        for text, metres in cases.items():
            with self.subTest(text=text):
                self.assertAlmostEqual(parse(text), metres, places=6)
        for bad in ("abc", "", "-2 mm", "0", "5 parsecs", "2 mm mm"):
            with self.subTest(bad=bad):
                self.assertIsNone(parse(bad))

    def test_a_bare_number_is_in_the_scene_units(self):
        # Scene unit scale 0.01 (centimetre scenes): "5" means 5 cm = 0.05 m, i.e. 5 Blender units.
        self.assertAlmostEqual(self.logic.parse_width("5", unit_scale=0.01), 5.0)
        self.assertAlmostEqual(self.logic.parse_width("5 cm", unit_scale=0.01), 5.0)

    def test_native_width_limits_apply_after_converting_units(self):
        parse = self.logic.parse_width
        self.assertIsNone(parse("1001 km"))
        self.assertIsNone(parse("2 cm", unit_scale=1e-9))
        self.assertIsNone(parse("1e-50 mm"))
        self.assertIsNone(parse("1e-48 in"))
        self.assertEqual(parse("1000 km"), 1e6)
        self.assertGreater(parse("1e-40 m"), 0)

    def test_widths_format_in_a_readable_unit(self):
        fmt = self.logic.format_width
        self.assertEqual([fmt(w) for w in (0.0346410, 0.12, 0.005, 1.5, 0.0005, 12.0)],
                         ["3.46 cm", "12 cm", "5 mm", "1.5 m", "0.5 mm", "12 m"])
        for width in (0.0346410, 0.12, 0.005, 1.5):   # What is shown reads back as (about) the same width.
            self.assertAlmostEqual(self.logic.parse_width(fmt(width)), width, delta=width * 0.005)

    def test_shapes_offer_as_now_when_the_measured_profile_is_none_of_them_or_mixed(self):
        steps, own = self.logic.shape_steps, self.logic.OWN
        self.assertEqual([v for v, _ in steps(0.5)], [0.25, 0.5, 0.75])
        self.assertEqual([v for v, _ in steps(0.62)], [0.25, 0.5, 0.75, own])    # Each bevel's own, never a copy.
        self.assertEqual([v for v, _ in steps(0.5, mixed=True)], [0.25, 0.5, 0.75, own])
        self.assertEqual([v for v, _ in steps(-1.0)], [0.25, 0.5, 0.75])

    def test_the_selected_shape_is_the_choice_else_what_the_bevels_all_have(self):
        steps, selected, own = self.logic.shape_steps, self.logic.shape_selected, self.logic.OWN
        self.assertEqual(selected(own, steps(0.62), 0.62), own)              # Nothing chosen, none named: As Now.
        for measured in (0.48, 0.51, 0.76):
            self.assertEqual(selected(own, steps(measured), measured), own)
        self.assertEqual(selected(own, steps(0.5, True), 0.5, True), own)    # Bevels differ: As Now.
        self.assertEqual(selected(0.27, steps(0.62), 0.62), 0.25)            # A choice: its nearest named shape.
        self.assertEqual(selected(own, steps(-1.0), -1.0), 0.5)              # One segment: rebuilt round.
        self.assertIsNone(selected(own, steps(-1.0), -1.0, segments=3))      # Unread curve: no shape is claimed.

    def test_segment_steps_include_the_measured_count(self):
        self.assertEqual(self.logic.segment_steps(5), [1, 2, 3, 4, 5, 6, 8, 12])
        self.assertEqual(self.logic.segment_steps(3), [1, 2, 3, 4, 6, 8, 12])

    def test_segments_selected_only_when_chosen_or_shared(self):
        selected = self.logic.segments_selected
        self.assertEqual(selected(0, 3, 3), 3)
        for low, high in ((2, 4), (3, 9)):
            self.assertEqual(selected(6, low, high), 6)
            self.assertEqual(selected(0, low, high), 0)  # Restore each strip's own count.

    def test_ranges_read_as_one_value_when_the_bevels_agree(self):
        self.assertEqual(self.logic.format_range(0.02, 0.0201), "2.01 cm")
        self.assertEqual(self.logic.format_range(0.002, 0.01), "2 mm–1 cm")
        self.assertEqual(self.logic.count_range(3, 3), "3")
        self.assertEqual(self.logic.count_range(2, 4), "2–4")

    def test_imperial_scenes_read_and_show_inches_and_feet(self):
        bare = self.logic.bare_unit
        self.assertAlmostEqual(bare('IMPERIAL', 'INCHES'), 0.0254)
        self.assertAlmostEqual(bare('IMPERIAL', 'ADAPTIVE'), 0.3048)
        self.assertAlmostEqual(bare('METRIC', 'ADAPTIVE', 0.01), 0.01)
        self.assertAlmostEqual(bare('METRIC', 'MILLIMETERS', 1.0), 0.001)
        # "2" in an inch scene is two inches, in mesh units (metres at unit scale 1).
        self.assertAlmostEqual(self.logic.parse_width("2", 1.0, bare('IMPERIAL', 'INCHES')), 0.0508)
        self.assertEqual(self.logic.format_width(0.0508, imperial=True), "2 in")
        self.assertEqual(self.logic.format_width(0.6096, imperial=True), "2 ft")


class CardNoticeKinds(unittest.TestCase):
    def test_the_cards_notice_kinds_are_the_kits(self):
        """Every notice the card draws names a kind ui_kit_status knows (v6: "warning" for the kit's "warn" raised a
        KeyError the moment a mesh with refused bevels was opened; no suite had reached that state). Read from the
        sources, so it fails here, before any window."""
        import ast
        addon = ROOT / "scripts/addons_core/angelo_agent"

        def assigned(path):
            values = {}
            for node in ast.parse((addon / path).read_text(encoding="utf-8")).body:
                if isinstance(node, ast.Assign):
                    targets = node.targets[0].elts if isinstance(node.targets[0], ast.Tuple) else node.targets
                    vals = node.value.elts if isinstance(node.value, ast.Tuple) else [node.value]
                    for target, value in zip(targets, vals):
                        if isinstance(target, ast.Name):
                            values[target.id] = value
            return values
        kinds = {key.value for key in assigned("ui_kit_status.py")["NOTICE_KINDS"].keys}
        card = assigned("bevel_edit_card.py")
        used = {name: card[name].value for name in ("INFO_KIND", "WARNING_KIND")}
        self.assertEqual({name: kind for name, kind in used.items() if kind not in kinds}, {}, sorted(kinds))
        source = (addon / "bevel_edit_card.py").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"\.notice\((?!INFO_KIND|WARNING_KIND)([^,]+),", source), [],
                         "the card names its notice kinds through INFO_KIND / WARNING_KIND")


class FoldedWarning(unittest.TestCase):
    """Folded to its title bar, the card keeps the warning it shows open (uiux-audit BV-3: "Edit Bevels · Mixed"
    gave no sign that some bevels can't be changed)."""

    def marks(self, refused, folded, shape_keys=False, strips=12):
        from types import SimpleNamespace
        sys.path.insert(0, str(ROOT / "tests/python/angelo_agent"))
        from angelo_agent import bevel_edit_card as card, bevel_edit_logic as logic, card_kit as kit
        from test_native_scatter_card import VIEW
        snapshot = logic.Snapshot(name="Mixed", mesh=True, strips=strips, refused=refused, measured_width=0.12,
                                  measured_segments=3, measured_profile=0.5, width=0.12, segments=3, profile=0.5)
        source = SimpleNamespace(name="Mixed", snapshot=lambda: snapshot, shape_keys=lambda: shape_keys,
                                 has_displacement=lambda: False, refused_parents=0)
        b = card.BevelEditCard(source)._build(VIEW, 1.0, 1000, kit.UiState(), snapshot, folded)
        return [item for item in b.items if item[0] == "icon" and item[1] == "alert"]

    def test_a_folded_card_with_refused_bevels_shows_the_warning_mark(self):
        self.assertEqual(len(self.marks(refused=2, folded=True)), 1)
        self.assertEqual(len(self.marks(refused=2, folded=True, strips=0)), 1)   # None can be changed.

    def test_no_mark_without_a_warning_or_when_open(self):
        self.assertEqual(self.marks(refused=0, folded=True), [])
        self.assertEqual(self.marks(refused=2, folded=False), [])   # Open, the notice itself says it.
        self.assertEqual(self.marks(refused=2, folded=True, shape_keys=True), [])   # Open, it shows shape keys only.


class InsertDetail(unittest.TestCase):
    """The agent's insert_detail operation (detail_insert_ops) and the blend's falloff, without Blender."""

    def setUp(self):
        from angelo_agent import detail_insert_ops
        self.ops = detail_insert_ops

    def test_against_the_pattern_and_the_operator(self):
        (declaration,) = self.ops.WRAPPED_OPS
        contract.check_declaration(self, "detail_insert_ops.py", declaration, "detail_insert_tool.py")
        self.assertEqual((declaration["kind"], declaration["mutates"]),
                         ("insert_detail", {"mesh", "object", "properties", "materials", "visibility"}))

    def test_registered_and_its_guide_example_calls_it(self):
        contract.check_registered(self, self.ops.WRAPPED_OPS[0])
        contract.check_guide_examples(self, self.ops.WRAPPED_OPS[0])

    def test_the_menu_row_is_a_member_of_the_model_group(self):
        from angelo_agent import chat_destinations as cd
        self.assertEqual(cd.PARENTS.get("insert_detail"), cd.MODEL_GROUP)

    def facts(self, nm=(0, 0), volume=(2.0, 2.012), faces=(1000, 1100), conformed=(26, 26), blended=40,
              verified_seam=True):
        return {"faces_before": faces[0], "faces_after": faces[1], "volume_before": volume[0],
                "volume_after": volume[1], "non_manifold_before": nm[0], "non_manifold_after": nm[1],
                "detail_vertices": conformed[1], "conformed_vertices": conformed[0], "sealed_loops": 0,
                "blended_corners": blended, "blend": 0.1, "size": 3.0, "milliseconds": 40.0,
                "seam_on_surface": verified_seam}

    def run_checks(self, parameters, facts):
        checks = self.ops.insert_detail_checks(parameters, {"target": {}}, {"target": {"insert_detail": facts}})
        return sorted(c["name"] for c in checks if not c["passed"])

    def test_good_insert_passes_and_each_failure_is_named(self):
        self.assertEqual(self.run_checks({}, self.facts()), [])
        self.assertEqual(self.run_checks({}, self.facts(nm=(0, 3))), ["stays_closed"])
        self.assertEqual(self.run_checks({}, self.facts(volume=(2.0, 2.0))), ["detail_added"])
        self.assertEqual(self.run_checks({}, self.facts(blended=0)), ["seam_blended"])
        self.assertEqual(self.run_checks({}, self.facts(verified_seam=False)), ["follows_surface"])
        self.assertEqual(self.run_checks({"conform": False}, self.facts(conformed=(0, 26))), [])

    def test_equal_counts_cannot_prove_conformance(self):
        for counts in ((8, 8), (48, 48)):
            facts = self.facts(conformed=counts)
            del facts["seam_on_surface"]
            self.assertEqual(self.run_checks({}, facts), ["follows_surface"])
        checks = self.ops.insert_detail_checks({}, {}, {"target": {"insert_detail": self.facts()}})
        self.assertIn("mesh units cubed", next(item["detail"] for item in checks if item["name"] == "detail_added"))

    def test_joined_shell_counts_and_an_unchanged_face_count(self):
        facts = self.facts(faces=(100, 100)) | {"shells_before": 2, "shells_after": 2}
        self.assertEqual(self.run_checks({}, facts), [])
        facts["shells_after"] = 3
        self.assertEqual(self.run_checks({}, facts), ["no_extra_shells"])

    def test_edge_subdivision_and_inside_cavity_keep_validation_facts_passing(self):
        for nm, shells in (((4, 5), (1, 1)), ((0, 0), (1, 2))):
            with self.subTest(nm=nm, shells=shells):
                facts = self.facts(nm=nm) | {"boundaries_preserved": True,
                                             "shells_before": shells[0], "shells_after": shells[1],
                                             "solid_shells_before": 1, "solid_shells_after": 1}
                self.assertEqual(self.run_checks({}, facts), [])

    def test_falloff_is_a_smoothstep_to_zero(self):
        from angelo_agent import detail_insert
        values = [detail_insert.falloff(d, 1.0) for d in (0.0, 0.25, 0.5, 0.75, 1.0, 2.0)]
        self.assertEqual(values[0], 1.0)
        self.assertAlmostEqual(values[2], 0.5)
        self.assertEqual(values[4:], [0.0, 0.0])
        self.assertTrue(all(a > b for a, b in zip(values[:4], values[1:5])))
        self.assertEqual(detail_insert.falloff(0.0, 0.0), 0.0)


class Receipt(unittest.TestCase):
    def test_guide_examples_do_not_read_old_or_missing_receipts_after_refusal(self):
        from angelo_agent import feature_guide

        cases = (("bevel_edit", "Crate", "mesh", "bevel_edit", "_angelo_bevel_edit"),
                 ("insert_detail", "Canister", "angelo", "insert_detail", "_angelo_insert_detail"))
        for guide_id, name, namespace, operator, prop in cases:
            (guide,) = [g for g in feature_guide.GUIDES if g.id == guide_id]
            code = guide.examples[0]["arguments"]["code"]
            for prior in ({}, {prop: SimpleNamespace(to_dict=lambda: {"previous": True})}):
                with self.subTest(guide=guide_id, had_receipt=bool(prior)):
                    bpy = SimpleNamespace(data=SimpleNamespace(objects={name: prior}),
                                          context=SimpleNamespace(temp_override=lambda **kw: nullcontext()),
                                          ops=SimpleNamespace(**{namespace: SimpleNamespace(
                                              **{operator: lambda **kw: {'CANCELLED'}})}))
                    local = {}
                    with patch.dict(sys.modules, {"bpy": bpy}):
                        exec(code, local)
                    self.assertEqual(local["result"], {"status": "CANCELLED"})

    def test_measured_facts_only(self):
        receipt = ops.bevel_edit_receipt({"target": {"bevel_edit": facts()}})
        self.assertEqual(receipt["strips"], 12)
        self.assertEqual(receipt["measured_width"], 0.1)
        self.assertNotIn("size", receipt)
        self.assertTrue(all(isinstance(v, (int, float, str)) for v in receipt.values()))


if __name__ == "__main__":
    unittest.main()
