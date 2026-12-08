# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A how-to card teaches a stock command only where it reproduces Angelo's edit, and says why not elsewhere. No Blender.

W-25 reviews of 66220d0dae4 and 55b7ead2602: Align Objects moves a child in its parent's frame and has no gap; a
Boolean modifier's default solver, material slots and operands differ from Angelo's bake; a Mirror modifier's weld
keeps a cap Angelo removes; Bridge, Grid Fill, Solidify and Poke build other profiles, rails and selections. Each of
those answers the kind's reason. Fill Holes is Angelo's CAP_HOLES exactly (the same holes_fill and Sides on the
same edges) unless Angelo's own normals pass ran after it. Every schema variant is expected one way or the other, so
deleting or widening a route fails here; Fill Holes' setting exists on its operator in this checkout; and a card
ends on whole operations.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import (action_boolean_spec, action_mesh_hygiene_spec, action_placement_spec,  # noqa: E402
                          action_spatial_spec, learn_cards, learn_routes)
from test_native_learn_routes import Lookup, all_routes, row  # noqa: E402


def hand(kind, **parameters):
    return learn_routes.hand({"kind": kind, "parameters": parameters})


def c_operator(idname):
    """The source of the C function that defines ``idname`` with the file's helpers it passes ``ot`` to, or ""."""
    module, name = idname.split(".")
    head = re.compile(r"\nvoid %s_OT_%s\(wmOperatorType \*ot\)\n\{" % (module.upper(), name))
    for path in sorted((ROOT / "source/blender/editors").rglob("*.cc")):
        text = path.read_text(encoding="utf-8", errors="replace")
        found = head.search(text)
        if found:
            body = text[found.end():text.index("\n}\n", found.end())]
            for helper in set(re.findall(r"\b(\w+)\(ot\b", body)):
                define = re.search(r"\nstatic void %s\(wmOperatorType \*ot\b[^)]*\)\n\{" % helper, text)
                if define:
                    body += text[define.end():text.index("\n}\n", define.end())]
            return body
    return ""


def py_operator(idname):
    """The annotated property names of the Python operator ``idname`` in Blender's scripts, or None."""
    for path in sorted((ROOT / "scripts/startup/bl_operators").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef) and any(
                    isinstance(item, ast.Assign) and any(getattr(t, "id", "") == "bl_idname" for t in item.targets)
                    and getattr(item.value, "value", None) == idname for item in node.body):
                return {item.target.id for item in node.body if isinstance(item, ast.AnnAssign)}
    return None


class Variants(unittest.TestCase):
    def test_every_bridge_fill_variant_is_fill_holes_or_the_reason(self):
        for operation in action_mesh_hygiene_spec.BRIDGE_FILL_OPERATIONS:
            for normals in (False, True):
                for chosen in ({}, {"edge_indices": [1, 2]}, {"edge_selector": {"boundary": "ONLY"}}):
                    with self.subTest(operation=operation, normals=normals, chosen=chosen):
                        found = hand("mesh_bridge_fill", operation=operation, recalculate_normals=normals, **chosen)
                        if operation == "CAP_HOLES" and not normals and chosen:
                            (route,) = found.routes
                            self.assertEqual((route.operator, route.settings, route.differs),
                                             ("mesh.fill_holes", (("max_hole_sides", "sides"),), learn_routes.BY_CLICK))
                        else:
                            self.assertEqual((found.routes, found.reason), ((), learn_routes.OWN_TOOL))
        # The schema's default runs Angelo's normals pass: no route unless the record turned it off. Without named
        # edges Angelo fills only boundary edges (a loose closed outline stays wire), which Select All would not.
        self.assertEqual(hand("mesh_bridge_fill", operation="CAP_HOLES", edge_indices=[1]).routes, ())
        self.assertEqual(hand("mesh_bridge_fill", operation="CAP_HOLES", recalculate_normals=False).routes, ())

    def test_boolean_align_and_a_merged_mirror_are_angelos_own(self):
        cases = [("mesh_boolean", {"operation": op, "cutter": "scn:c:1", "solver": solver})
                 for op in action_boolean_spec.BOOLEAN_OPERATIONS for solver in (None,) + action_boolean_spec.BOOLEAN_SOLVERS]
        cases += [("object_align", {"mode": mode, "axis": "X", "reference": "scn:r:1"}) for mode in action_spatial_spec.ALIGN_MODES]
        cases += [("object_align", {"mode": "MIN", "axis": "Z", "value": 0.0})]
        cases += [("object_arrange", {"mode": "MIRROR_GEOMETRY", "merge_into_target": True, "sources": ["scn:a:1"]})]
        for kind, parameters in cases:
            with self.subTest(kind=kind, parameters=parameters):
                found = learn_routes.hand({"kind": kind, "parameters": parameters})
                self.assertEqual((found.routes, found.reason), ((), learn_routes.OWN_TOOL))
        for mode in sorted(set(action_placement_spec.ARRANGE_MODES) - {"MIRROR_GEOMETRY"}) + ["MIRROR_GEOMETRY"]:
            with self.subTest(mode=mode):   # The arrangements that repeat a step, a mirror kept as a copy too.
                self.assertEqual(hand("object_arrange", mode=mode, merge_into_target=False).reason,
                                 learn_routes.AS_A_PATTERN)


class Sources(unittest.TestCase):
    def test_the_fill_holes_setting_exists_on_its_operator(self):
        """This module's route, in the checkout's own source (test_blender_learn_routes proves every route's settings
        in the running app, operators whose properties a helper in another file defines included)."""
        checked = set()
        for kind, parameters, route in all_routes():
            if kind != "mesh_bridge_fill" or not route.settings:
                continue
            with self.subTest(kind=kind, operator=route.operator):
                names = py_operator(route.operator)
                if names is not None:
                    self.assertLessEqual({rna for _, rna in route.settings}, names)
                else:
                    body = c_operator(route.operator)
                    self.assertTrue(body, "no definition of %s in source/blender/editors" % route.operator)
                    for _, rna in route.settings:
                        self.assertIn('"%s"' % rna, body)
                checked.add(route.operator)
        self.assertIn("mesh.fill_holes", checked)


class Cards(unittest.TestCase):
    def test_a_card_ends_on_whole_operations(self):
        operation = {"kind": "transform", "parameters": {"location": [0, 0, 1], "rotation": [0, 0, 1],
                                                         "scale": [1, 1, 2]}}   # Three commands by hand.
        lookup = Lookup(operators={"transform.translate", "transform.rotate", "transform.resize"})
        found = learn_cards.steps(row(*[operation] * 40), lookup)
        self.assertLessEqual(len(found), learn_cards.MAX_STEPS)
        self.assertEqual(len(found) % 3, 0)   # Never an operation cut before its last command.
        self.assertEqual(found[-1].title, "<transform.resize>")
        one = {"kind": "transform", "parameters": {"location": [0, 0, 1]}}
        self.assertEqual(len(learn_cards.steps(row(*[one] * 200), Lookup(operators={"transform.translate"}))),
                         learn_cards.MAX_STEPS)


if __name__ == "__main__":
    unittest.main()
