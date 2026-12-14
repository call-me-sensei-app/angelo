# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side pure-Python tests for Angelo's 3D Viewport Reference & Hair Trace Guide System.

Covers:
1. Zero top-level bpy/numpy imports across learn_guide_spec, learn_viewport_guide,
   tool_specs, and hair_card.
2. Read-only deferred tool registration (`angelo_coach_guide`), frozen schema/limit
   tables (`read_only`), exclusion from COLLABORATOR_TOOLS, and compact schema size.
3. Exhaustive validation for SHOW (curves, ribbons, arrows, rings, boxes, spheres,
   points, highlight_object, steps/current_step/shortcut, color), HAIR_PRESET,
   CLEAR, MEASURE_FIT, case-insensitive normalization, and invalid-input refusals.
4. `learn_viewport_guide` state lifecycle (`show`, `active`, `active_preset`, `clear`),
   3D primitive builders (chevrons, arrows, rings, oriented boxes, spheres), ribbon
   grid triangulation, and `compute_pill_rect` viewport clamping.
5. `learn_guide_spec.measure_fit_points` quantitative scoring (EXCELLENT vs shifted/short
   traces, rings/boxes/spheres/arrows/points/ribbons, and refusal cases).
6. `HairCard` Trace Guide segmented control in LTR & RTL (`<= 540` px height budget)
   and action dispatch for `angelo.learn_hair_guide`.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import json
import math
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ADDON_PARENT = HERE.parents[2] / "scripts/addons_core"
sys.path.insert(0, str(ADDON_PARENT))
sys.path.insert(0, str(HERE))

from angelo_agent import (  # noqa: E402
    card_kit,
    hair_card,
    learn_guide_spec as gspec,
    learn_viewport_guide as vg,
    plan_kinds,
    tool_specs,
    ui_text,
    ui_tokens,
)
from test_native_scatter_card import VIEW  # noqa: E402


class TestLearnGuideImportsAndRegistration(unittest.TestCase):
    def test_zero_top_level_bpy_or_numpy_imports(self):
        script = (
            "import sys; "
            f"sys.path.insert(0, {str(ADDON_PARENT)!r}); "
            "import angelo_agent.learn_guide_spec, angelo_agent.learn_viewport_guide, "
            "angelo_agent.tool_specs, angelo_agent.hair_card; "
            "bad = [m for m in ('bpy', 'gpu', 'blf', 'bmesh', 'mathutils', 'numpy') if m in sys.modules]; "
            "assert not bad, f'Unexpected top-level imports: {bad}'"
        )
        res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, msg=res.stderr or res.stdout)

    def test_tool_registration_deferred_read_only_and_frozen(self):
        names = {t["name"]: t for t in tool_specs.TOOLS}
        self.assertIn("angelo_coach_guide", names)
        tool = names["angelo_coach_guide"]
        self.assertTrue(tool["annotations"]["readOnlyHint"])
        self.assertFalse(tool["annotations"]["destructiveHint"])
        self.assertFalse(tool["annotations"]["openWorldHint"])
        self.assertIn("angelo_coach_guide", tool_specs.READ_ONLY_TOOLS)
        self.assertIn("angelo_coach_guide", plan_kinds.DEFERRED_TOOLS)
        self.assertNotIn("angelo_coach_guide", tool_specs.COLLABORATOR_TOOLS)
        self.assertNotIn("angelo_coach_guide", {t["name"] for t in tool_specs.declared_dynamic()})
        schema_bytes = len(json.dumps(tool, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(schema_bytes, 1600)
        with self.assertRaises(TypeError):
            gspec.LIMITS["curves"] = 999
        with self.assertRaises(TypeError):
            gspec.LEARN_GUIDE_SCHEMA["properties"]["action"]["type"] = "integer"


class TestLearnGuideValidation(unittest.TestCase):
    def test_clear_and_measure_fit_validation(self):
        self.assertEqual(tool_specs.validate_call("angelo_coach_guide", {"action": "clear"}), {"action": "CLEAR"})
        self.assertEqual(tool_specs.validate_call("angelo_coach_guide", {"action": "MEASURE_FIT"}), {"action": "MEASURE_FIT"})
        self.assertEqual(
            tool_specs.validate_call("angelo_coach_guide", {"action": "measure_fit", "object_name": "HairGuide_01"}),
            {"action": "MEASURE_FIT", "object_name": "HairGuide_01"},
        )
        with self.assertRaises(ValueError):
            tool_specs.validate_call("angelo_coach_guide", {"action": "CLEAR", "title": "extra"})
        with self.assertRaises(ValueError):
            tool_specs.validate_call("angelo_coach_guide", {"action": "MEASURE_FIT", "title": "extra"})

    def test_hair_preset_validation_all_presets_and_overrides(self):
        for preset in gspec.HAIR_PRESETS:
            out = tool_specs.validate_call(
                "angelo_coach_guide",
                {
                    "action": "hair_preset",
                    "hair_preset": preset.lower(),
                    "scalp_object": "HeroFemale_Head",
                    "steps": ["Draw curves", "Bridge wall", "Thicken"],
                    "current_step": 2,
                    "shortcut": "F",
                    "color": "amber",
                },
            )
            self.assertEqual(out["action"], "HAIR_PRESET")
            self.assertEqual(out["hair_preset"], preset)
            self.assertEqual(out["scalp_object"], "HeroFemale_Head")
            self.assertEqual(out["current_step"], 2)
            self.assertEqual(out["shortcut"], "F")
            self.assertEqual(out["color"], "AMBER")
        with self.assertRaises(ValueError):
            tool_specs.validate_call("angelo_coach_guide", {"action": "HAIR_PRESET"})
        with self.assertRaises(ValueError):
            tool_specs.validate_call("angelo_coach_guide", {"action": "HAIR_PRESET", "hair_preset": "UNKNOWN"})
        with self.assertRaises(ValueError):
            tool_specs.validate_call(
                "angelo_coach_guide",
                {"action": "HAIR_PRESET", "hair_preset": "FRONT_BANGS", "highlight_object": "Cube"},
            )
        with self.assertRaises(ValueError):
            tool_specs.validate_call(
                "angelo_coach_guide",
                {"action": "HAIR_PRESET", "hair_preset": "FRONT_BANGS", "points": [[0, 0, 0]]},
            )

    def test_show_validation_all_shapes_and_hud(self):
        args = {
            "action": "show",
            "title": "Bevel & Extrude Roof",
            "hint": "Press Ctrl+B to bevel edges, then E to extrude",
            "step_label": "Step 2/4",
            "steps": ["Select edges", "Bevel", "Extrude", "Verify"],
            "current_step": 2,
            "shortcut": "Ctrl+B",
            "color": "teal",
            "highlight_object": "RoofMesh",
            "curves": [
                {"points": [[0, 0, 0], [0.1, 0, 0.2], [0.2, 0, 0.3]], "label": "1", "closed": False},
                [[0, 0.1, 0], [0.2, 0.1, 0.2]],
            ],
            "ribbons": [
                {"verts": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "tris": [[0, 1, 2]], "edges": [[0, 1]]},
                {"grid": [[[0, 0, 0], [1, 0, 0]], [[0, 1, 0], [1, 1, 0]]]},
            ],
            "arrows": [{"start": [0, 0, 0], "end": [0, 0, 0.5], "label": "Up"}],
            "rings": [{"center": [0, 0, 0.5], "normal": [0, 1, 0], "radius": 0.2, "label": "Loop"}],
            "boxes": [
                {"center": [0, 0, 1], "size": [0.4, 0.2, 0.3], "rotation": [0, 0, 0.5], "label": "Target"},
                {"center": [1, 0, 0], "size": 0.25},
                {"min": [-1, -1, 0], "max": [1, 1, 2], "label": "Bounds"},
            ],
            "spheres": [{"center": [0, 0, 1.5], "radius": 0.08, "label": "Joint"}],
            "points": [{"location": [0, -0.5, 1.2], "label": "Key"}, {"co": [1, 0, 1]}, [0, 1, 0]],
        }
        out = tool_specs.validate_call("angelo_coach_guide", args)
        self.assertEqual(out["action"], "SHOW")
        self.assertEqual(len(out["curves"]), 2)
        self.assertEqual(out["curves"][1]["label"], "2")
        self.assertEqual(len(out["ribbons"]), 2)
        self.assertEqual(len(out["boxes"]), 3)
        self.assertEqual(out["boxes"][1]["size"], [0.25, 0.25, 0.25])
        self.assertEqual(len(out["points"]), 3)
        self.assertEqual(out["points"][1]["location"], [1.0, 0.0, 1.0])

    def test_show_validation_rejects_invalid_inputs(self):
        bad_cases = [
            {"action": "INVALID"},
            {"action": "SHOW"},
            {"action": "SHOW", "unknown_field": 1},
            {"action": "SHOW", "hair_preset": "FRONT_BANGS", "title": "x"},
            {"action": "SHOW", "object_name": "Cube", "title": "x"},
            {"action": "SHOW", "title": "bad\nnewline"},
            {"action": "SHOW", "steps": ["A", "B"], "current_step": 3},
            {"action": "SHOW", "steps": ["A"], "current_step": True},
            {"action": "SHOW", "curves": [{"points": [[0, 0, 0]]}]},
            {"action": "SHOW", "curves": [{"points": [[float("nan"), 0, 0], [1, 0, 0]]}]},
            {"action": "SHOW", "arrows": [{"start": [0, 0, 0], "end": [0, 0, 0]}]},
            {"action": "SHOW", "rings": [{"center": [0, 0, 0], "normal": [0, 0, 0], "radius": 0.1}]},
            {"action": "SHOW", "rings": [{"center": [0, 0, 0], "radius": 0.0}]},
            {"action": "SHOW", "spheres": [{"center": [0, 0, 0], "radius": -0.1}]},
            {"action": "SHOW", "ribbons": [{"verts": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "tris": [[0, 1, 9]]}]},
            {"action": "SHOW", "boxes": [{"center": [0, 0, 0]}]},
        ]
        for payload in bad_cases:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    tool_specs.validate_call("angelo_coach_guide", payload)


class TestViewportGuideStateAndGeometry(unittest.TestCase):
    def tearDown(self):
        vg.clear()

    def test_show_active_copy_and_clear_lifecycle(self):
        self.assertIsNone(vg.active())
        self.assertEqual(vg.active_preset(), "")
        summary = vg.show(
            steps=("Trace bangs", "Bridge wall", "Thicken"),
            current_step=2,
            shortcut="F",
            curves=[{"points": [(0, 0, 0), (0, 0, 0.2), (0.1, 0, 0.2)], "closed": True}],
            ribbons=[{"grid": [[(0, 0, 0), (1, 0, 0)], [(0, 1, 0), (1, 1, 0)]]}],
            arrows=[{"start": (0, 0, 0), "end": (0, 0, 0.4), "label": "Dir"}],
            rings=[{"center": (0, 0, 0), "normal": (0, 0, 1), "radius": 0.1}],
            boxes=[{"min": (-0.5, -0.5, 0), "max": (0.5, 0.5, 1.0)}],
            spheres=[{"center": (0, 0, 1), "radius": 0.05}],
            points=[(0.2, 0.2, 0.2)],
            preset="FRONT_BANGS",
        )
        self.assertTrue(summary["active"])
        self.assertEqual(summary["title"], "Bridge wall")
        self.assertEqual(summary["step_label"], "2 / 3")
        self.assertEqual(summary["shortcut"], "F")
        self.assertEqual(summary["counts"], {
            "curves": 1, "ribbons": 1, "arrows": 1, "rings": 1, "boxes": 1, "spheres": 1, "points": 1,
        })
        self.assertEqual(vg.active_preset(), "FRONT_BANGS")

        snap = vg.active()
        self.assertEqual(len(snap["curves"][0]["points"]), 4)  # auto-closed
        self.assertEqual(len(snap["ribbons"][0]["verts"]), 4)
        self.assertEqual(len(snap["ribbons"][0]["tris"]), 2)
        self.assertEqual(len(snap["ribbons"][0]["edges"]), 4)
        snap["title"] = "MUTATED"
        self.assertEqual(vg.active()["title"], "Bridge wall")

        cleared = vg.clear()
        self.assertEqual(cleared, {"active": False, "cleared": True})
        self.assertIsNone(vg.active())
        self.assertEqual(vg.clear(), {"active": False, "cleared": False})

    def test_3d_builders_and_hud_pill_clamping(self):
        chevrons = vg.build_curve_chevrons([(0, 0, 0), (0, 0, 0.5), (0, 0, 1.0)])
        self.assertEqual(len(chevrons), 16)  # 2 chevrons * 2 orthogonal planes * 2 wings * 2 endpoints

        arrow = vg.build_arrow_segments((0, 0, 0), (0, 0, 0.5))
        self.assertEqual(len(arrow), 10)  # shaft + 4 arrowhead fins
        self.assertEqual(arrow[0], (0, 0, 0))
        self.assertEqual(arrow[1], (0, 0, 0.5))

        ring = vg.build_ring_polyline((1.0, 2.0, 3.0), normal=(0.0, 1.0, 0.0), radius=0.25, segments=24)
        self.assertEqual(len(ring), 25)
        self.assertAlmostEqual(math.dist(ring[0], ring[-1]), 0.0, places=6)
        for pt in ring:
            self.assertAlmostEqual(pt[1], 2.0, places=5)
            self.assertAlmostEqual(math.hypot(pt[0] - 1.0, pt[2] - 3.0), 0.25, places=5)

        box = vg.build_box_edges((0, 0, 0), (2.0, 4.0, 6.0), rotation=(0.0, 0.0, math.pi * 0.5))
        self.assertEqual(len(box), 24)
        max_x = max(abs(p[0]) for p in box)
        max_y = max(abs(p[1]) for p in box)
        self.assertAlmostEqual(max_x, 2.0, places=5)  # 4.0/2 rotated onto X
        self.assertAlmostEqual(max_y, 1.0, places=5)  # 2.0/2 rotated onto Y

        circles = vg.build_sphere_circles((0, 0, 0), 0.1, segments=16)
        self.assertEqual(len(circles), 3)
        self.assertTrue(all(len(c) == 17 for c in circles))

        for rw, rh in ((1920, 1080), (640, 480), (220, 140)):
            x, y, w, h = vg.compute_pill_rect(rw, rh, 1.0, 460.0, 88.0)
            self.assertGreaterEqual(x, 0.0)
            self.assertGreaterEqual(y, 0.0)
            self.assertLessEqual(x + w, rw + 1e-6)
            self.assertLessEqual(y + h, rh + 1e-6)

        self.assertEqual(vg._resolve_accent("AMBER"), ui_tokens.AMBER)
        self.assertEqual(vg._resolve_accent((0.2, 0.4, 0.6, 0.8)), (0.2, 0.4, 0.6, 0.8))


class TestMeasureFitScoring(unittest.TestCase):
    def tearDown(self):
        vg.clear()

    def test_exact_vs_displaced_curve_fit(self):
        c1 = [(0.0, -0.10, 1.60 - 0.015 * i) for i in range(10)]
        c2 = [(0.06, -0.09, 1.60 - 0.015 * i) for i in range(10)]
        vg.show(
            title="Trace Front Bangs",
            curves=[{"points": c1, "label": "1"}, {"points": c2, "label": "2"}],
            preset="FRONT_BANGS",
        )
        guide = vg.active()

        exact = gspec.measure_fit_points(guide, user_polylines=[c1, c2], matched_objects=["Guide_1", "Guide_2"])
        self.assertTrue(exact["ok"])
        self.assertEqual(exact["fit_grade"], "EXCELLENT")
        self.assertLess(exact["mean_error_mm"], 1.5)
        self.assertGreaterEqual(exact["coverage_ratio"], 0.95)
        self.assertAlmostEqual(exact["length_ratio"], 1.0, places=2)
        self.assertEqual(exact["preset"], "FRONT_BANGS")

        shifted = [(p[0], p[1] - 0.045, p[2]) for p in c1[:5]]
        off = gspec.measure_fit_points(guide, user_polylines=[shifted], matched_objects=["Guide_1"])
        self.assertTrue(off["ok"])
        self.assertGreater(off["mean_error_mm"], 35.0)
        self.assertLess(off["coverage_ratio"], 0.5)
        self.assertLess(off["length_ratio"], 0.4)
        self.assertIn("curve", off["worst_point_region"])
        self.assertEqual(off["fit_grade"], "NEEDS_ADJUSTMENT")

    def test_non_curve_shapes_and_refusals(self):
        self.assertFalse(gspec.measure_fit_points(None, user_vertices=[(0, 0, 0)])["ok"])
        vg.show(title="Text only", hint="Read this")
        self.assertFalse(gspec.measure_fit_points(vg.active(), user_vertices=[(0, 0, 0)])["ok"])

        vg.show(title="Ring Target", rings=[{"center": (0, 0, 1.0), "normal": (0, 0, 1), "radius": 0.1, "label": "Collar"}])
        ring_pts = vg.build_ring_polyline((0, 0, 1.0), (0, 0, 1), 0.1, segments=24)
        res_ring = gspec.measure_fit_points(vg.active(), user_vertices=ring_pts, matched_objects=["CollarMesh"])
        self.assertTrue(res_ring["ok"])
        self.assertEqual(res_ring["reference_kind"], "rings")
        self.assertEqual(res_ring["fit_grade"], "EXCELLENT")

        vg.show(
            title="Mixed Rig/Light Targets",
            boxes=[{"center": (0, 0, 0.5), "size": (0.2, 0.2, 0.2), "label": "Torso"}],
            spheres=[{"center": (0, 0, 0.8), "radius": 0.05, "label": "HeadJoint"}],
            arrows=[{"start": (0, -0.4, 0.8), "end": (0, -0.1, 0.8), "label": "KeyLight"}],
            points=[{"location": (0.3, 0, 0.8), "label": "Rim"}],
        )
        self.assertFalse(gspec.measure_fit_points(vg.active())["ok"])
        res_mix = gspec.measure_fit_points(
            vg.active(), user_vertices=[(0, 0, 0.5), (0, 0, 0.8), (0.3, 0, 0.8)], matched_objects=["Rig"],
        )
        self.assertTrue(res_mix["ok"])
        self.assertEqual(res_mix["reference_kind"], "mixed")


class TestHairCardTraceGuideControl(unittest.TestCase):
    def tearDown(self):
        vg.clear()

    def test_trace_guide_row_ltr_rtl_budget_and_action_dispatch(self):
        calls = []

        class _FakeSource:
            def snapshot(self):
                return hair_card.Snapshot(names=("HeroHead", "Guide1", "Guide2"), curve_count=2, mesh_count=1, wall_count=1)

            def apply(self, action, options, host):
                return (True, "ok")

            def set_trace_guide(self, preset, host):
                calls.append(preset)

        class _FakeHost:
            def __init__(self):
                self.redraws = 0

            def redraw(self):
                self.redraws += 1

            def close(self, reason):
                pass

        ui = card_kit.UiState()
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                card = hair_card.HairCard(_FakeSource())
                plan = card.layout(VIEW, 1280, 900, 1.0, ui)
                self.assertLessEqual(plan.card[3], 540.0, f"HairCard height {plan.card[3]:.1f} exceeded 540 (rtl={rtl})")
                seg_values = [value for _rect, action, value in plan.hits if action == "trace_guide"]
                self.assertEqual(seg_values, ["FRONT_BANGS", "SIDE_LOCKS", "BACK_LAYER", "BRAID_PATH", "OFF"])

        host = _FakeHost()
        card = hair_card.HairCard(_FakeSource())
        card.act("trace_guide", "FRONT_BANGS", host)
        card.act("trace_guide", "BRAID_PATH", host)
        card.act("trace_guide", "OFF", host)
        self.assertEqual(calls, ["FRONT_BANGS", "BRAID_PATH", "OFF"])
        self.assertEqual(card.trace_guide, "OFF")
        self.assertEqual(host.redraws, 3)


if __name__ == "__main__":
    unittest.main()
