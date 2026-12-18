# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed Lasso region tool in picture markup and 3D viewport Lasso Target Area selection. No Blender required."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import math
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from angelo_agent import (  # noqa: E402
    chat_destinations as cd,
    input_policy,
    lasso_target_math as ltm,
    markup_doc as md,
    markup_geometry as mg,
    markup_layout as ml,
    markup_message as mm,
    markup_store as ms,
    markup_tools as mt,
    markup_view as mv,
    plus_glyphs,
)
from angelo_agent.references import ReferenceStore  # noqa: E402

IMAGE = "0b9c6f6e-7a4f-4e4f-9d43-0b1d6d1c2e3a"
MARKED = "5f0e1c1a-2b2c-4d4e-8f8f-123456789abc"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def _tri_area(tris):
    total = 0.0
    for i in range(0, len(tris), 3):
        (ax, ay), (bx, by), (cx, cy) = tris[i], tris[i + 1], tris[i + 2]
        total += 0.5 * abs((bx - ax) * (cy - ay) - (by - ay) * (cx - ax))
    return total


class LassoMathTests(unittest.TestCase):
    def test_point_in_polygon_convex_and_concave(self):
        square = [(10, 10), (110, 10), (110, 110), (10, 110)]
        self.assertTrue(ltm.point_in_polygon(60, 60, square))
        self.assertFalse(ltm.point_in_polygon(5, 60, square))
        self.assertFalse(ltm.point_in_polygon(120, 60, square))
        # Concave U-shape: pocket in the middle top must test outside.
        u_shape = [(0, 0), (100, 0), (100, 100), (70, 100), (70, 30), (30, 30), (30, 100), (0, 100)]
        self.assertTrue(ltm.point_in_polygon(15, 80, u_shape))
        self.assertTrue(ltm.point_in_polygon(85, 80, u_shape))
        self.assertTrue(ltm.point_in_polygon(50, 15, u_shape))
        self.assertFalse(ltm.point_in_polygon(50, 70, u_shape))
        self.assertFalse(ltm.point_in_polygon(10, 10, [(0, 0), (20, 20)]))

    def test_simplify_closed_polygon_bounds_and_collinear_cleanup(self):
        # Dense square perimeter with redundant collinear samples.
        dense = ([(x, 0) for x in range(0, 100, 2)] + [(100, y) for y in range(0, 100, 2)]
                 + [(x, 100) for x in range(100, 0, -2)] + [(0, y) for y in range(100, 0, -2)] + [(0, 0)])
        simple = ltm.simplify_closed_polygon(dense, tolerance=0.75)
        self.assertEqual(len(simple), 4)
        self.assertAlmostEqual(ltm.polygon_area(simple), 10000.0, places=2)
        huge = [(500 + 200 * math.cos(math.tau * i / 5000) + (i % 2) * 8,
                 500 + 200 * math.sin(math.tau * i / 5000)) for i in range(5000)]
        capped = ltm.simplify_closed_polygon(huge, tolerance=0.5, limit=ltm.MAX_POINTS)
        self.assertLessEqual(len(capped), ltm.MAX_POINTS)
        self.assertGreaterEqual(len(capped), 3)

    def test_resample_polygon_caps_vertices_cleanly(self):
        circle = [(500 + 150 * math.cos(math.tau * i / 200), 400 + 150 * math.sin(math.tau * i / 200))
                  for i in range(200)]
        sampled = ltm.resample_polygon(circle, max_vertices=32, as_int=True)
        self.assertLessEqual(len(sampled), 32)
        self.assertGreaterEqual(len(sampled), 24)
        self.assertTrue(all(isinstance(c, int) for pt in sampled for c in pt))
        self.assertAlmostEqual(ltm.polygon_area(sampled) / ltm.polygon_area(circle), 1.0, delta=0.05)

    def test_ear_clipping_triangulates_convex_concave_and_noisy_lassos(self):
        u_shape = [(0, 0), (100, 0), (100, 100), (70, 100), (70, 30), (30, 30), (30, 100), (0, 100)]
        expected = ltm.polygon_area(u_shape)
        self.assertAlmostEqual(expected, 10000.0 - 40.0 * 70.0, places=2)
        for poly in (u_shape, list(reversed(u_shape))):
            tris = ltm.triangulate_polygon(poly)
            self.assertEqual(len(tris) % 3, 0)
            self.assertGreater(len(tris), 0)
            self.assertAlmostEqual(_tri_area(tris), expected, places=2)
        # Concave star polygon.
        star = [(100 + (60 if i % 2 == 0 else 25) * math.cos(math.tau * i / 12),
                 100 + (60 if i % 2 == 0 else 25) * math.sin(math.tau * i / 12)) for i in range(12)]
        self.assertAlmostEqual(_tri_area(ltm.triangulate_polygon(star)), ltm.polygon_area(star), places=1)
        # Self-intersecting figure-8 must terminate cleanly without crashing.
        figure8 = [(0, 0), (100, 100), (100, 0), (0, 100), (50, 120)]
        tris = ltm.triangulate_polygon(figure8)
        self.assertEqual(len(tris) % 3, 0)
        # Degenerate collinear polygon -> empty.
        self.assertEqual(ltm.triangulate_polygon([(0, 0), (50, 0), (100, 0)]), [])

    def test_region_to_picture_points_flips_y_and_scales(self):
        mapped = ltm.region_to_picture_points([(0, 0), (1600, 900), (800, 450), (-10, 950)],
                                              region_size=(1600, 900), picture_size=(800, 450))
        self.assertEqual(mapped, [[0.0, 450.0], [800.0, 0.0], [400.0, 225.0], [0.0, 0.0]])
        with self.assertRaises(ValueError):
            ltm.region_to_picture_points([(10, 10)], (0, 100), (100, 100))

    def test_summarize_and_validate_spatial_hits(self):
        raw_hits = [
            {"name": f"Obj_{i:02d}", "type": "MESH", "enclosed_vertices": i * 10, "enclosed_faces": i * 5,
             "sample_face_indices": list(range(100)), "world_bbox_min": [-1.0, -2.0, 0.0],
             "world_bbox_max": [1.0, 2.0, float(i + 1)]}
            for i in range(20)
        ]
        summary = ltm.summarize_spatial_hits(
            raw_hits,
            camera={"perspective": "PERSP", "location": [0, -5, 2], "view_direction": [0, 1, -0.2], "lens_mm": 50.0},
            region_px=[100.4, 200.6, 150.2, 80.7],
        )
        self.assertEqual(len(summary["objects"]), ltm.MAX_SPATIAL_OBJECTS)
        self.assertEqual(summary["objects"][0]["name"], "Obj_19")
        self.assertEqual(len(summary["objects"][0]["sample_face_indices"]), ltm.MAX_SAMPLE_FACES)
        self.assertEqual(summary["objects"][0]["sample_face_indices"][0], 0)
        self.assertEqual(summary["objects"][0]["sample_face_indices"][-1], 99)
        self.assertEqual(summary["world_bbox_min"], [-1.0, -2.0, 0.0])
        self.assertEqual(summary["world_bbox_max"], [1.0, 2.0, 20.0])
        self.assertEqual(summary["world_center"], [0.0, 0.0, 10.0])
        self.assertEqual(summary["region_px"], [100, 201, 150, 81])
        self.assertEqual(summary["camera"]["perspective"], "PERSP")
        json.dumps(summary)
        # Strict validation rejects bad inputs.
        for broken in (
            "not-a-dict",
            {"unknown_key": 1},
            {"world_center": [0.0, float("nan"), 1.0]},
            {"world_center": [0.0, float("inf"), 1.0]},
            {"world_center": [True, 0.0, 0.0]},
            {"objects": [{"name": "A", "type": "MESH", "enclosed_faces": -1}]},
            {"objects": [{"name": "A", "type": "MESH", "sample_face_indices": list(range(33))}]},
            {"objects": [{"name": f"O{i}", "type": "MESH"} for i in range(17)]},
            {"region_px": [0, 0, -5, 10]},
        ):
            with self.subTest(broken=repr(broken)[:60]), self.assertRaises(ValueError):
                ltm.validate_spatial(broken)


class LassoMarkupIntegrationTests(unittest.TestCase):
    def _spatial(self):
        return ltm.summarize_spatial_hits(
            [{"name": "Character_Head", "type": "MESH", "enclosed_vertices": 42, "enclosed_faces": 36,
              "sample_face_indices": [1, 4, 9, 15], "world_bbox_min": [-0.2, -0.2, 1.4],
              "world_bbox_max": [0.2, 0.2, 1.8]}],
            camera={"perspective": "PERSP", "location": [0, -2.5, 1.6], "view_direction": [0, 1, 0], "lens_mm": 50},
            region_px=[120, 80, 140, 110],
        )

    def test_doc_lasso_mark_hits_moves_restyles_and_round_trips_spatial(self):
        doc = md.MarkupDoc(IMAGE, (800, 600), spatial=self._spatial())
        self.assertIn("lasso", md.KINDS)
        mid = doc.add_mark("lasso", points=[(100, 100), (220, 100), (220, 200), (100, 200)], colour="teal", width=2)
        self.assertIsNotNone(mid)
        self.assertIsNone(doc.add_mark("lasso", points=[(10, 10), (20, 20)]))
        self.assertIsNone(doc.add_mark("lasso", points=[(10, 10), (50, 10), (90, 10)]))   # Zero area.
        # Hit works inside polygon AND near any edge (including closing edge).
        self.assertEqual(doc.hit((160, 150), tolerance=4), mid)
        self.assertEqual(doc.hit((102, 150), tolerance=4), mid)
        self.assertIsNone(doc.hit((50, 50), tolerance=4))
        doc.move(mid, 25, -15)
        self.assertEqual(doc.mark(mid)["points"][0], [125.0, 85.0])
        doc.restyle(mid, colour="amber", width=3)
        self.assertEqual((doc.mark(mid)["colour"], doc.mark(mid)["width"]), ("amber", 3))
        again = md.MarkupDoc.from_dict(json.loads(json.dumps(doc.to_dict())))
        self.assertEqual(again.to_dict(), doc.to_dict())
        self.assertEqual(again.spatial, doc.spatial)
        # Backwards compatibility: doc with spatial=None has no "spatial" key.
        plain = md.MarkupDoc(IMAGE, (800, 600))
        self.assertNotIn("spatial", plain.to_dict())
        # Corrupt spatial in draft raises ValueError.
        bad = {**doc.to_dict(), "spatial": {"objects": "corrupt"}}
        with self.assertRaises(ValueError):
            md.MarkupDoc.from_dict(bad)

    def test_session_lasso_tool_shortcut_drag_move_erase_and_undo(self):
        self.assertIn("lasso", mt.TOOLS)
        self.assertEqual(mt.TOOL_KEYS["L"], "lasso")
        doc = md.MarkupDoc(IMAGE, (800, 600))
        session = mt.Session(doc, mv.View((800, 600), (0, 0, 800, 600), margins=(0, 0, 0, 0)))
        session.set_mode("markup")
        session.key("L")
        self.assertEqual(session.tool, "lasso")
        # Live drag produces pending["kind"] == "lasso".
        session.press(*session.view.to_region(100, 100))
        session.move(*session.view.to_region(240, 100))
        session.move(*session.view.to_region(240, 220))
        session.move(*session.view.to_region(100, 220))
        self.assertEqual(session.pending["kind"], "lasso")
        session.release(*session.view.to_region(100, 220))
        self.assertEqual(len(doc.marks), 1)
        self.assertEqual(doc.marks[0]["kind"], "lasso")
        self.assertEqual(doc.history_size, 1)
        # Select inside lasso and move it.
        session.set_tool("select")
        session.press(*session.view.to_region(160, 160))
        self.assertEqual(session.selected, doc.marks[0]["id"])
        session.move(*session.view.to_region(190, 180))
        session.release(*session.view.to_region(190, 180))
        self.assertEqual(doc.marks[0]["points"][0], [130.0, 120.0])
        # Eraser removes lasso crossing its interior.
        session.set_tool("eraser")
        session.press(*session.view.to_region(100, 180))
        session.move(*session.view.to_region(200, 180))
        session.release(*session.view.to_region(200, 180))
        self.assertEqual(doc.marks, [])
        session.key("Z", command=True)
        self.assertEqual(len(doc.marks), 1)

    def test_geometry_layout_message_and_store_pipeline(self):
        doc = md.MarkupDoc(IMAGE, (800, 600), spatial=self._spatial())
        circle = [(300 + 80 * math.cos(math.tau * i / 100), 250 + 60 * math.sin(math.tau * i / 100))
                  for i in range(100)]
        mid = doc.add_mark("lasso", points=circle, colour="teal", width=2)
        doc.instructions = "Smooth the crease on the forehead"
        # Geometry emits closed loop.
        polylines = mg.lines(doc.mark(mid), doc.size)
        self.assertEqual(len(polylines), 1)
        self.assertTrue(polylines[0][1])
        # Layout includes lasso button with key L.
        plan = ml.layout(1000, 700, 1.0, "markup", False, lambda t, s: len(t) * s * 0.55)
        lasso_btn = next(i for i in plan["bar"] if i["action"] == "tool" and i["value"] == "lasso")
        self.assertEqual(lasso_btn["label"][1]["key"], "L")
        # Message emits compact polygon <= 32 integer vertices + target_region_3d + flatten_ops lasso op.
        block = mm.model_block(doc, MARKED)
        self.assertEqual(block["marks"][0]["kind"], "lasso")
        self.assertLessEqual(len(block["marks"][0]["polygon"]), 32)
        self.assertTrue(all(isinstance(c, int) for pt in block["marks"][0]["polygon"] for c in pt))
        self.assertEqual(block["target_region_3d"]["objects"][0]["name"], "Character_Head")
        self.assertIn("target_region_3d", block["about"])
        ops = mm.flatten_ops(doc)
        self.assertEqual(ops[0][0], "lasso")
        self.assertEqual(ops[0][2], md.COLOURS["teal"])
        # Store round-trips draft and freezes spatial into turn_context.
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "view.png"
            src.write_bytes(PNG)
            store = ReferenceStore(Path(folder) / "state", str(uuid.uuid4()))
            original = store.import_images([src])[0]
            marked = store.new_observation("view.png (marked up)")
            Path(marked["path"]).write_bytes(PNG)
            d = md.MarkupDoc(original["id"], (800, 600), spatial=self._spatial())
            d.add_mark("lasso", points=[(100, 100), (200, 100), (200, 200), (100, 200)], colour="teal")
            d.instructions = "Refine topology here"
            ms.save_draft(store, d)
            loaded = ms.load_draft(store, original["id"])
            self.assertEqual(loaded.spatial, d.spatial)
            sent = ms.freeze(store, loaded, original, marked)
            ctx = ms.turn_context(store, sent)
            parsed = json.loads(ctx.split(ms.MARKUP_HEADING, 1)[1])[0]
            self.assertEqual(parsed["target_region_3d"]["objects"][0]["name"], "Character_Head")
            self.assertEqual(parsed["marks"][0]["kind"], "lasso")


class LassoViewportOperatorTests(unittest.TestCase):
    def test_menu_registration_glyph_and_policy_classification(self):
        self.assertEqual(cd.PARENTS.get("lasso_target"), cd.INSPECT_GROUP)
        self.assertNotIn("lasso_target", cd.TOP_LEVEL)
        self.assertIn("angelo.lasso_target_select", input_policy.HOLDING_TOOLS)
        self.assertIn("lasso_target", plus_glyphs.DRAWINGS)
        src = (ADDON / "lasso_target_select.py").read_text(encoding="utf-8")
        for token in (
            "document_scene.refusal",
            "view_editor.interaction_active",
            "markup_ui._drawable",
            "markup_message.room",
            "markup_ui.view_rows",
            "encode_within",
            "owned_paths.require_writable",
            "canvas_rtl.begin(",
            "canvas_rtl.end()",
            "input_policy.overlay_passes(event, context.window_manager)",
            "def cancel(self, context):",
            "def _on_load_pre(",
            'bl_options = {\'INTERNAL\'}',
        ):
            self.assertIn(token, src, token)

    def test_modal_navigation_cancel_too_small_and_commit_flow(self):
        from blender_stand_in import StandIn
        with StandIn(["lasso_target_select"]) as mods:
            lts = mods["lasso_target_select"]
            op = lts.ANGELO_OT_lasso_target_select()
            op.area_pointer = 42
            op.window_uid = 1
            op.points = []
            op.dragging = False
            op.message = lts.HINT
            removed = []
            fake_space = SimpleNamespace(draw_handler_remove=lambda h, region: removed.append((h, region)))
            op._handler = (fake_space, "H1")
            lts._tool["op"] = op
            redrawn = []
            restored = []
            region = SimpleNamespace(type='WINDOW', x=0, y=0, width=800, height=600, session_uid=7)
            area = SimpleNamespace(type='VIEW_3D', session_uid=42, regions=[region],
                                   tag_redraw=lambda: redrawn.append(True))
            window = SimpleNamespace(session_uid=1, cursor_modal_restore=lambda: restored.append(True))
            wm = SimpleNamespace(keyconfigs=None)
            ctx = SimpleNamespace(window=window, window_manager=wm, area=area, region=region,
                                  evaluated_depsgraph_get=lambda: "DG")

            def ev(kind, value='PRESS', x=200, y=200):
                return SimpleNamespace(type=kind, value=value, mouse_x=x, mouse_y=y,
                                       mouse_region_x=x, mouse_region_y=y,
                                       shift=False, ctrl=False, alt=False, oskey=False)

            # Navigation passes through before drag starts.
            self.assertEqual(op.modal(ctx, ev('WHEELUPMOUSE')), {'PASS_THROUGH'})
            self.assertEqual(op.modal(ctx, ev('MIDDLEMOUSE')), {'PASS_THROUGH'})
            # Tiny drag warns TOO_SMALL and keeps modal running.
            self.assertEqual(op.modal(ctx, ev('LEFTMOUSE', 'PRESS', 100, 100)), {'RUNNING_MODAL'})
            self.assertEqual(op.modal(ctx, ev('MOUSEMOVE', 'NOTHING', 104, 104)), {'RUNNING_MODAL'})
            self.assertEqual(op.modal(ctx, ev('LEFTMOUSE', 'RELEASE', 104, 104)), {'RUNNING_MODAL'})
            self.assertEqual(op.message, lts.TOO_SMALL)
            self.assertEqual(op.points, [])
            # Valid drag commits cleanly and calls _capture_and_open.
            captured = []
            import angelo_agent
            fake_ui = SimpleNamespace(get_controller=lambda: "CTRL")
            with mock.patch.dict(sys.modules, {"angelo_agent.ui": fake_ui}), \
                    mock.patch.object(angelo_agent, "ui", fake_ui, create=True), \
                    mock.patch.object(lts, "_capture_and_open", side_effect=lambda *a: captured.append(a)):
                op.modal(ctx, ev('LEFTMOUSE', 'PRESS', 100, 100))
                op.modal(ctx, ev('MOUSEMOVE', 'NOTHING', 260, 100))
                op.modal(ctx, ev('MOUSEMOVE', 'NOTHING', 260, 240))
                op.modal(ctx, ev('MOUSEMOVE', 'NOTHING', 100, 240))
                res = op.modal(ctx, ev('LEFTMOUSE', 'RELEASE', 100, 240))
            self.assertEqual(res, {'FINISHED'})
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0][0], "CTRL")
            self.assertEqual(len(captured[0][4]), 4)
            self.assertEqual(removed, [("H1", 'WINDOW')])
            self.assertIsNone(lts._tool["op"])
            self.assertTrue(restored)
            # ESC and RIGHTMOUSE cancel cleanly and remove draw handler.
            for cancel_key in ('ESC', 'RIGHTMOUSE'):
                op2 = lts.ANGELO_OT_lasso_target_select()
                op2.area_pointer, op2.window_uid, op2.points, op2.dragging, op2.message = 42, 1, [], False, lts.HINT
                op2._handler = (fake_space, "H_" + cancel_key)
                lts._tool["op"] = op2
                self.assertEqual(op2.modal(ctx, ev(cancel_key, 'PRESS')), {'CANCELLED'})
                self.assertIsNone(lts._tool["op"])
                self.assertIn(("H_" + cancel_key, 'WINDOW'), removed)


if __name__ == "__main__":
    unittest.main()
