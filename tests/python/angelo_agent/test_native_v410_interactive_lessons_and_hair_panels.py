# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python host unit tests for v4.1.0 Offline Interactive Lessons, Card Control Spotlighting,
and Stylized Hair Artist Ergonomics (Shapeable Panels, Panel Marker, 3D Sketch, Sub-Assembly Migration, Head Proxy).
"""

import suite_isolation  # noqa: F401

import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
ADDON_PARENT = HERE.parents[2] / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_schemas,
    action_signature_card,
    agent_catalog_data,
    agent_catalog_examples,
    agent_catalog_ux,
    card_kit,
    feature_guide,
    game_dev_card,
    garment_studio_card,
    hair_card,
    hair_panel_workflow_math as pmath,
    learn_guide_spec as gspec,
    learn_lessons_spec as lspec,
    learn_viewport_guide as vg,
    light_mixer_card,
    plan_kinds,
    tool_specs,
    ui_tokens,
    v30_fluids_card,
)
from test_native_scatter_card import VIEW  # noqa: E402


class _MockSpotlightView:
    def __init__(self):
        self.shapes = []
        self.strokes = []
        self.texts = []
        self._font = 0

    def shape(self, x, y, w, h, color, radius=0):
        self.shapes.append((x, y, w, h, color, radius))

    def stroke(self, x1, y1, x2, y2, color=None, thickness=1.2):
        self.strokes.append((x1, y1, x2, y2, color, thickness))

    def text(self, value, x, y, size=14, color=None, font=None, shaped=True):
        self.texts.append((value, x, y, size))

    def measure(self, text, size, font=0):
        return len(str(text)) * float(size) * 0.55


class TestPillar1InteractiveLessonsAndSpotlights(unittest.TestCase):
    def tearDown(self):
        vg.clear()

    def test_zero_top_level_bpy_or_numpy_imports(self):
        script = (
            "import sys; "
            f"sys.path.insert(0, {str(ADDON_PARENT)!r}); "
            "import angelo_agent.learn_lessons_spec, angelo_agent.learn_guide_spec, "
            "angelo_agent.learn_viewport_guide, angelo_agent.hair_panel_workflow_math, angelo_agent.hair_card; "
            "bad = [m for m in ('bpy', 'gpu', 'blf', 'bmesh', 'mathutils', 'numpy') if m in sys.modules]; "
            "assert not bad, f'Unexpected top-level imports: {bad}'"
        )
        res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, msg=res.stderr or res.stdout)

    def test_builtin_lessons_catalog_frozen_and_complete(self):
        self.assertGreaterEqual(len(lspec.BUILTIN_LESSONS), 6)
        self.assertIn("stylized_hair_panels", lspec.LESSON_BY_ID)
        self.assertEqual(len(lspec.get_lesson("stylized_hair_panels")["steps"]), 6)
        with self.assertRaises(TypeError):
            lspec.LESSON_BY_ID["fake"] = {}
        listing = lspec.list_lessons()
        self.assertEqual(len(listing), len(lspec.BUILTIN_LESSONS))
        for item in listing:
            self.assertGreaterEqual(item["step_count"], 3)
            self.assertTrue(item["title"])

    def test_coach_guide_schema_budget_and_spotlight_validation(self):
        tool = next(t for t in tool_specs.TOOLS if t["name"] == "angelo_coach_guide")
        schema_bytes = len(json.dumps(tool, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(schema_bytes, 1600, f"Schema exceeded 1600 B: {schema_bytes}")
        self.assertIn("angelo_coach_guide", tool_specs.READ_ONLY_TOOLS)
        self.assertIn("angelo_coach_guide", plan_kinds.DEFERRED_TOOLS)

        self.assertEqual(
            tool_specs.validate_call("angelo_coach_guide", {"action": "list_lessons"}),
            {"action": "LIST_LESSONS"},
        )
        self.assertEqual(
            tool_specs.validate_call("angelo_coach_guide", {"action": "list_controls"}),
            {"action": "LIST_CONTROLS"},
        )
        with self.assertRaises(ValueError):
            tool_specs.validate_call("angelo_coach_guide", {"action": "LIST_LESSONS", "title": "bad"})
        with self.assertRaises(ValueError):
            tool_specs.validate_call("angelo_coach_guide", {"action": "LIST_CONTROLS", "title": "bad"})

        shown = tool_specs.validate_call(
            "angelo_coach_guide",
            {
                "action": "SHOW",
                "highlight_control": "stylized_hair:add_panel",
                "spotlight_hint": "Click + to add bangs panel",
            },
        )
        self.assertEqual(shown["highlight_control"], "stylized_hair:add_panel")
        self.assertEqual(shown["spotlight_hint"], "Click + to add bangs panel")
        for bad in ("nocolon", "bad space:act", "a:b:c:d", ""):
            with self.assertRaises(ValueError, msg=bad):
                tool_specs.validate_call("angelo_coach_guide", {"action": "SHOW", "highlight_control": bad})

    def test_lesson_session_watch_takeover_verify_rewind_complete(self):
        sess = lspec.LessonSession()
        snap = sess.start("stylized_hair_panels", auto_watch=True)
        self.assertTrue(snap["active"])
        self.assertEqual(snap["state"], "WATCHING")
        self.assertEqual(snap["step_number"], 1)
        self.assertFalse(snap["can_prev"])

        # Watch animation crosses 0.55 apply threshold exactly once
        self.assertFalse(sess.advance_demo_progress(0.5, duration_s=3.0))
        self.assertTrue(sess.advance_demo_progress(1.5, duration_s=3.0))
        self.assertFalse(sess.advance_demo_progress(0.5, duration_s=3.0))

        # Seamless user takeover on first viewport click
        self.assertTrue(sess.notify_user_takeover("viewport_click"))
        self.assertEqual(sess.state, "TAKEOVER")
        self.assertFalse(sess.notify_user_takeover("second_click"))

        # Advance to step 2 (sketch_plan) and test predicate verification
        sess.next_step(auto_watch=False)
        self.assertEqual(sess.step_index, 1)
        self.assertTrue(sess.snapshot()["can_prev"])
        ok, _ = sess.check_step_complete({"objects": []})
        self.assertFalse(ok)
        ok, _ = sess.check_step_complete({"objects": [{"name": "Angelo_HairSketch", "props": {"angelo_hair_sketch"}}]})
        self.assertTrue(ok)
        self.assertEqual(sess.state, "STEP_DONE")

        # Rewind < Back clears forward applied flags
        sess.prev_step(auto_watch=False)
        self.assertEqual(sess.step_index, 0)
        self.assertNotIn(1, sess.demo_applied_steps)

        # Advance to completion: COMPLETED must deactivate session cleanly
        for _ in range(6):
            sess.next_step(auto_watch=False)
        self.assertEqual(sess.state, "COMPLETED")
        self.assertFalse(sess.active)
        self.assertFalse(sess.snapshot()["can_next"])

        # mark_demo_failed must transition to FAILED without awarding step completion
        sess.start("stylized_hair_panels", auto_watch=True)
        sess.mark_demo_failed("Simulated failure")
        self.assertEqual(sess.state, "FAILED")
        self.assertNotIn(0, sess.completed_steps)

        sess.exit()
        self.assertFalse(sess.active)
        self.assertEqual(sess.state, "IDLE")

    def test_viewport_guide_spotlight_and_lesson_bar_layout_and_hit_test(self):
        vg.show(
            title="Shape Panel",
            highlight_control="stylized_hair:add_panel",
            spotlight_hint="Pick Bangs or Back",
            lesson_bar={
                "lesson_title": "Stylized Hair",
                "step_title": "Place & Shape",
                "body": "Pull green control vertices with soft falloff.",
                "watch_prompt": "Watch, or take over at any moment",
                "state": "WATCHING",
                "step_number": 3,
                "step_count": 6,
                "can_prev": True,
                "can_next": True,
                "demo_progress": 0.4,
            },
            scene_uid=1,
        )
        spot = vg.active_control_spotlight("stylized_hair")
        self.assertIsNotNone(spot)
        self.assertEqual(spot["action"], "add_panel")
        self.assertEqual(spot["hint"], "Pick Bangs or Back")
        self.assertIsNone(vg.active_control_spotlight("garment_studio"))

        layout = vg.compute_lesson_bar_layout(1280, 720, 1.0, vg.active()["lesson_bar"])
        bx, by, bw, bh = layout["bar"]
        self.assertGreaterEqual(bx, 16.0)
        self.assertLessEqual(bx + bw, 1280 - 16.0)
        self.assertGreaterEqual(by, 16.0)
        vg._STATE["bar_hits"] = layout
        for key in ("prev", "watch", "next", "exit"):
            rx, ry, rw, rh = layout["buttons"][key]
            self.assertEqual(vg.hit_test_lesson_bar(rx + rw * 0.5, ry + rh * 0.5), key)
        self.assertEqual(vg.hit_test_lesson_bar(bx + 10.0, by + 10.0), "bar")
        self.assertIsNone(vg.hit_test_lesson_bar(2.0, 2.0))

    def test_card_draw_spotlight_renders_glow_and_hint(self):
        from types import SimpleNamespace
        fake_plan = SimpleNamespace(
            card=(20.0, 40.0, 380.0, 460.0),
            hits=[((36.0, 220.0, 140.0, 30.0), "add_panel", None)],
        )
        view = _MockSpotlightView()
        fake_gpu = SimpleNamespace(state=SimpleNamespace(blend_set=lambda *_a: None))
        prev_gpu = sys.modules.get("gpu")
        sys.modules["gpu"] = fake_gpu
        try:
            from angelo_agent import card_draw
            with ui_tokens.themed():
                card_draw.draw_spotlight(
                    view, fake_plan,
                    {"action": "add_panel", "value": None, "hint": "Add bangs sheet"},
                    1.0, 0.5,
                )
        finally:
            if prev_gpu is None:
                sys.modules.pop("gpu", None)
            else:
                sys.modules["gpu"] = prev_gpu
        self.assertGreaterEqual(len(view.shapes), 2)
        self.assertGreaterEqual(len(view.strokes), 4)
        self.assertTrue(any("Add bangs sheet" in t[0] for t in view.texts))


class TestPillar2HairPanelWorkflowMathAndDiscovery(unittest.TestCase):
    def _make_flat_grid(self, su=4, sv=4):
        verts = []
        for iv in range(sv + 1):
            v = iv / float(sv)
            for iu in range(su + 1):
                u = iu / float(su)
                verts.append(((u - 0.5) * 0.20, -0.11, 1.60 - v * 0.20))
        return verts

    def test_soft_falloff_displace_symmetry_and_radius(self):
        verts = self._make_flat_grid(4, 4)
        # Pull left-side vertex (-0.05, -0.11, 1.50) with mirror_x=True
        anchor = (-0.05, -0.11, 1.50)
        new_v, moved, affected = pmath.soft_falloff_displace(
            verts, anchor, (0.01, -0.02, -0.01), soft_radius_m=0.06, mirror_x=True, mirror_cx=0.0,
        )
        self.assertGreaterEqual(moved, 2)
        self.assertEqual(moved, len(affected))
        # Left vertex idx (iv=2, iu=1 -> idx=11) and mirrored right vertex (iv=2, iu=3 -> idx=13)
        self.assertAlmostEqual(new_v[11][1] - verts[11][1], new_v[13][1] - verts[13][1], places=5)
        self.assertAlmostEqual(new_v[11][0] - verts[11][0], -(new_v[13][0] - verts[13][0]), places=5)
        # Far corners beyond soft_radius_m stay untouched
        self.assertEqual(new_v[0], verts[0])
        self.assertEqual(new_v[-1], verts[-1])

    def test_panel_uv_eval_and_world_projection_roundtrip(self):
        verts = self._make_flat_grid(4, 4)
        grid = pmath.reshape_panel_grid(verts, 4, 4)
        pos, nrm, _tu, _tv = pmath.evaluate_panel_uv(grid, 0.35, 0.65)
        self.assertAlmostEqual(pos[0], (0.35 - 0.5) * 0.20, places=5)
        self.assertAlmostEqual(pos[2], 1.60 - 0.65 * 0.20, places=5)
        self.assertGreater(abs(nrm[1]), 0.9)
        uv_back, dist = pmath.project_world_to_panel_uv(grid, pos)
        self.assertLess(dist, 1e-4)
        self.assertAlmostEqual(uv_back[0], 0.35, places=3)
        self.assertAlmostEqual(uv_back[1], 0.65, places=3)

    def test_marker_stroke_outline_fill_erase_symmetry_and_tree_tiers(self):
        canvas = pmath.empty_strand_canvas()
        # Center stroke: mirror_x=True must NOT duplicate on symmetry centerline
        added_c = pmath.add_stroke_strand(
            canvas, [(0.50, 0.90), (0.50, 0.08)], width_u=0.12, tier="TRUNK", mirror_x=True,
        )
        self.assertEqual(len(added_c), 1)
        # Auto-ordered root -> tip (v ascending)
        self.assertLess(added_c[0]["center_uv"][0][1], added_c[0]["center_uv"][-1][1])

        # Off-center stroke: mirror_x=True adds symmetric partner
        added_s = pmath.add_stroke_strand(
            canvas, [(0.22, 0.10), (0.18, 0.52), (0.24, 0.92)],
            width_u=0.10, tier="BRANCH", parent_id=added_c[0]["id"], mirror_x=True,
        )
        self.assertEqual(len(added_s), 2)
        self.assertAlmostEqual(added_s[0]["center_uv"][0][0], 1.0 - added_s[1]["center_uv"][0][0], places=4)

        # Outline + interior right-click fill
        wide_poly = [(0.15, 0.12), (0.38, 0.12), (0.42, 0.55), (0.28, 0.92), (0.14, 0.55)]
        with self.assertRaises(ValueError):
            pmath.add_outline_fill_strand(canvas, wide_poly, fill_seed_uv=(0.90, 0.90))
        filled = pmath.add_outline_fill_strand(
            canvas, wide_poly, fill_seed_uv=(0.26, 0.45), tier="TWIG", mirror_x=True,
        )
        self.assertEqual(len(filled), 2)
        self.assertEqual(filled[0]["kind"], "OUTLINE_FILL")

        # 3D projection preserves tier radial layering & produces valid polygon tris
        grid = pmath.reshape_panel_grid(self._make_flat_grid(4, 4), 4, 4)
        rails_trunk = pmath.strand_to_3d_rails(grid, added_c[0])
        rails_twig = pmath.strand_to_3d_rails(grid, filled[0])
        self.assertEqual(rails_trunk["tier"], "TRUNK")
        self.assertEqual(rails_twig["tier"], "TWIG")
        verts_3d, tris_3d = pmath.strand_polygon_3d(grid, filled[0])
        self.assertGreaterEqual(len(verts_3d), 8)
        self.assertGreaterEqual(len(tris_3d), 6)

        # Ctrl-erase removes targeted strand cleanly
        before_n = len(canvas["strands"])
        er = pmath.erase_strands_at(canvas, [], strand_id=filled[1]["id"])
        self.assertEqual(er["removed"], [filled[1]["id"]])
        self.assertEqual(len(canvas["strands"]), before_n - 1)

    def test_sketch_presets_proxy_match_and_subassemblies(self):
        c, r = (0.0, 0.0, 1.54), (0.098, 0.109, 0.120)
        for preset in pmath.SKETCH_PRESETS:
            strokes = pmath.build_sketch_preset_strokes(c, r, preset=preset)
            self.assertGreaterEqual(len(strokes), 6)
            mask = pmath.rasterize_sketch_silhouette(strokes, c, res=32, view="FRONT")
            self.assertTrue(any(any(row) for row in mask))

        for shape in pmath.HEAD_PROXY_SHAPES:
            pv, pf = pmath.build_head_proxy_mesh_data(c, r, shape=shape)
            self.assertGreater(len(pv), 100)
            self.assertGreater(len(pf), 100)
        # Perfect ellipsoid matches closely; off-center reports CENTER_X; oversized reports SCALE_DOWN
        pv_anime, _ = pmath.build_head_proxy_mesh_data(c, r, shape="ANIME_HEAD")
        m_ok = pmath.compute_proxy_patch_match(pv_anime, c, (r[0] * 0.94, r[1] * 1.04, r[2] * 1.14), tolerance_mm=12.0)
        self.assertTrue(m_ok["x_centered"])
        self.assertGreater(m_ok["patch_match_ratio"], 0.45)
        m_off_x = pmath.compute_proxy_patch_match(pv_anime, (0.05, 0.0, 1.54), r)
        self.assertEqual(m_off_x["verdict"], "CENTER_X")

        for sub in pmath.SUBASSEMBLY_PRESETS:
            data = pmath.build_subassembly_curves(sub, c, r)
            self.assertEqual(data["preset"], sub)
            self.assertGreaterEqual(len(data["locks"]), 1)

    def test_schema_discovery_and_hair_card_height_budget(self):
        # Validate all 9 stylized_hair_panel operations through canonical action_schemas
        for op_name, extra in (
            ("CREATE", {"preset": "FRONT_BANGS"}),
            ("SHAPE_POINTS", {"panel_object": "obj_00000001", "delta": [0.0, -0.01, 0.0], "soft_radius_m": 0.05, "mirror_x": True}),
            ("PAINT_STRAND", {"panel_object": "obj_00000001", "points_uv": [[0.2, 0.1], [0.2, 0.9]], "mirror_x": True}),
            ("ERASE_STRAND", {"panel_object": "obj_00000001", "points_uv": [[0.2, 0.5]], "radius_u": 0.05}),
            ("COMPILE_LOCKS", {"panel_objects": ["obj_00000001"], "profile": "DIAMOND"}),
            ("SKETCH_PLAN", {"sketch_preset": "ANIME_BOB"}),
            ("MIGRATE_SUBASSEMBLY", {"subassembly_preset": "FLUFFY_TAIL"}),
            ("HEAD_PROXY", {"proxy_shape": "ANIME_HEAD"}),
            ("INSPECT", {}),
        ):
            op = action_catalog.validate_operation(
                {"kind": "stylized_hair_panel", "target": None, "parameters": {"operation": op_name, **extra}},
            )
            self.assertEqual(op["parameters"]["operation"], op_name)

        # Discovery parity across feature_guide & agent_catalog_ux
        fg_map = {g.id: g for g in feature_guide.GUIDES}
        self.assertIn("interactive_lessons", fg_map)
        self.assertIn("hair_panel_workflow", fg_map)
        res_lessons, found_l = feature_guide.lookup(["interactive_lessons", "hair_panel_workflow"])
        self.assertEqual(found_l, ["interactive_lessons", "hair_panel_workflow"])
        self.assertEqual(len(res_lessons["features"]), 2)
        feat_search = agent_catalog_ux.search_action_catalog("interactive tutorial watch take over", scope="FEATURE")
        self.assertTrue(any(f.get("id") == "interactive_lessons" for f in feat_search.get("matches", ())), feat_search)
        panel_search = agent_catalog_ux.search_action_catalog("panel marker outline fill fluffy tail", scope="FEATURE")
        self.assertTrue(any(f.get("id") == "hair_panel_workflow" for f in panel_search.get("matches", ())), panel_search)
        cat = agent_catalog_ux.search_action_catalog("panel_marker", scope="ACTION")
        self.assertIn("stylized_hair_panel", [a.get("kind") for a in cat.get("matches", ())])

        # HairCard collapsed default height stays <= 540px and expanded panels section exposes all 6 controls
        class _Src:
            def snapshot(self):
                return hair_card.Snapshot(names=("HeroHead",), mesh_count=1)
        card = hair_card.HairCard(_Src())
        plan_closed = card.layout(VIEW, 1280, 720, 1.0, card_kit.UiState())
        self.assertLessEqual(plan_closed.card[3], 540.0)
        card.panels_open = True
        plan_open = card.layout(VIEW, 1280, 720, 1.0, card_kit.UiState())
        open_actions = {a for _r, a, _v in plan_open.hits}
        for act in ("hair_sketch_plan", "hair_panel_sculpt", "hair_panel_marker",
                    "hair_panel_compile", "hair_migrate_part", "hair_migrate_blend", "hair_head_proxy"):
            self.assertIn(act, open_actions)

    def test_audit_gates_auth_readonly_geometry_and_control_registry(self):
        # 1. Write-set authorization: SHAPE_POINTS / PAINT_STRAND / ERASE_STRAND report panel_object as written reference
        for op_name, extra in (
            ("SHAPE_POINTS", {"panel_object": "obj_00000001", "delta": [0.0, -0.01, 0.0]}),
            ("PAINT_STRAND", {"panel_object": "obj_00000001", "points_uv": [[0.2, 0.1], [0.2, 0.9]]}),
            ("ERASE_STRAND", {"panel_object": "obj_00000001", "strand_id": "strand_001"}),
        ):
            op = action_catalog.validate_operation(
                {"kind": "stylized_hair_panel", "target": None, "parameters": {"operation": op_name, **extra}},
            )
            self.assertIn("obj_00000001", action_catalog.written_references(op))

        # 2. Cross-field validation rejects missing required params & contradictory combinations
        for bad_params in (
            {"operation": "SHAPE_POINTS"},
            {"operation": "PAINT_STRAND", "panel_object": "obj_00000001", "points_uv": [[0.5, 0.5]]},
            {"operation": "PAINT_STRAND", "panel_object": "obj_00000001", "outline_fill": True, "points_uv": [[0.1, 0.1], [0.2, 0.2]]},
            {"operation": "ERASE_STRAND", "panel_object": "obj_00000001"},
            {"operation": "COMPILE_LOCKS", "panel_objects": ["obj_00000001", "obj_00000001"]},
            {"operation": "SKETCH_PLAN", "clear_sketch": True, "strokes_world": [[[0, 0, 0], [0, 0, 1]]]},
            {"operation": "MIGRATE_SUBASSEMBLY", "source_blend": "/tmp/not_a_blend.obj"},
        ):
            with self.assertRaises(ValueError, msg=str(bad_params)):
                action_catalog.validate_operation({"kind": "stylized_hair_panel", "target": None, "parameters": bad_params})

        # 3. Read-only classification for stylized_hair_panel(INSPECT)
        self.assertTrue(agent_catalog_examples.is_read_only_program(
            {"operations": [{"kind": "stylized_hair_panel", "target": None, "parameters": {"operation": "INSPECT"}}]},
        ))
        self.assertFalse(agent_catalog_examples.is_read_only_program(
            {"operations": [{"kind": "stylized_hair_panel", "target": None, "parameters": {"operation": "CREATE"}}]},
        ))

        # 4. Skewed planar quad UV projection exactness
        skew_grid = [
            [(0.0, 0.0, 0.0), (1.4, 0.2, 0.0)],
            [(0.3, 1.1, 0.0), (1.8, 1.5, 0.0)],
        ]
        target_pt, _n, _tu, _tv = pmath.evaluate_panel_uv(skew_grid, 0.5, 0.5)
        uv_found, dist = pmath.project_world_to_panel_uv(skew_grid, target_pt)
        self.assertLess(dist, 1e-6)
        self.assertAlmostEqual(uv_found[0], 0.5, places=5)
        self.assertAlmostEqual(uv_found[1], 0.5, places=5)

        # 5. Multi-island SIDE_LOCKS (198 verts) preserves both islands & outward_sign=-1 on island 1
        verts_left = self._make_flat_grid(8, 10)
        verts_right = [(-x, y, z) for x, y, z in verts_left]
        islands = pmath.reshape_panel_islands(verts_left + verts_right, 8, 10)
        self.assertEqual(len(islands), 2)
        self.assertEqual(islands[0]["mirror_island"], 1)
        self.assertEqual(islands[1]["outward_sign"], -1.0)
        canvas = pmath.empty_strand_canvas()
        added = pmath.add_stroke_strand(
            canvas, [(0.45, 0.1), (0.45, 0.9)], mirror_x=True,
            island=0, mirror_island=islands[0]["mirror_island"], mirror_flip_u=islands[0]["mirror_flip_u"],
        )
        self.assertEqual(len(added), 2)
        self.assertEqual({s["island"] for s in added}, {0, 1})

        # 6. Concave U-shaped outline fill stays strictly inside the seeded arm & tip centers symmetrically
        u_poly = [
            (0.10, 0.10), (0.30, 0.10), (0.30, 0.70), (0.70, 0.70),
            (0.70, 0.10), (0.90, 0.10), (0.90, 0.90), (0.10, 0.90),
        ]
        c_u = pmath.empty_strand_canvas()
        u_added = pmath.add_outline_fill_strand(c_u, u_poly, fill_seed_uv=(0.20, 0.30), samples=12)
        # Upper rows in left arm must stay strictly inside u in [0.10, 0.30], never crossing empty middle (0.5)
        self.assertLessEqual(u_added[0]["right_uv"][2][0], 0.31)
        # Symmetric convex box tip must center at exact 0.5000
        box_poly = [(0.20, 0.10), (0.80, 0.10), (0.80, 0.90), (0.20, 0.90)]
        c_box = pmath.empty_strand_canvas()
        box_added = pmath.add_outline_fill_strand(c_box, box_poly, fill_seed_uv=(0.50, 0.50), samples=10)
        self.assertAlmostEqual(box_added[0]["center_uv"][-1][0], 0.5, places=4)

        # 7. Middle-gap eraser splits strand into 2 pieces (never bridging the gap) + detaches removed parents
        c_er = pmath.empty_strand_canvas()
        pmath.add_stroke_strand(c_er, [(0.3, 0.05), (0.3, 0.95)], samples=14)
        er = pmath.erase_strands_at(c_er, [(0.3, 0.50)], radius_u=0.12)
        self.assertEqual(len(er["split_created"]), 1)
        self.assertEqual(len(c_er["strands"]), 2)

        # 8. Head proxy 100% self-match for all 3 shapes
        c0, r0 = (0.0, 0.0, 1.54), (0.098, 0.109, 0.120)
        for shp in pmath.HEAD_PROXY_SHAPES:
            pv, _pf = pmath.build_head_proxy_mesh_data(c0, r0, shape=shp)
            res_m = pmath.compute_proxy_patch_match(pv, c0, r0, shape=shp)
            self.assertEqual(res_m["verdict"], "MATCHED", msg=f"{shp}: {res_m}")
            self.assertGreaterEqual(res_m["patch_match_ratio"], 0.99, msg=f"{shp}: {res_m}")
            self.assertLessEqual(res_m["mean_abs_error_mm"], 0.1, msg=f"{shp}: {res_m}")

        # 9. Responsive lesson bar at 480x400@2x stays strictly inside viewport & disabled Prev returns 'bar'
        narrow = vg.compute_lesson_bar_layout(480, 400, 2.0, {"can_prev": False, "can_next": True, "hint": "Orbit"})
        bx, by, bw, bh = narrow["bar"]
        self.assertGreaterEqual(bx, 0.0)
        self.assertLessEqual(bx + bw, 480.0)
        ex, ey, ew, eh = narrow["buttons"]["exit"]
        self.assertLessEqual(ex + ew, 480.0)
        vg._STATE["bar_hits"] = narrow
        px, py, pw, ph = narrow["buttons"]["prev"]
        self.assertEqual(vg.hit_test_lesson_bar(px + pw * 0.5, py + ph * 0.5), "bar")

        # 10. Contract test: EVERY highlight_control in BUILTIN_LESSONS exists on its real card after reveal_control()
        class _FakeHairSrc:
            def snapshot(self):
                return hair_card.Snapshot(names=("HeroHead",), mesh_count=1, wall_count=1)

        class _FakeGarmentSrc:
            def __init__(self, has_flex=False):
                self._has_flex = has_flex

            def snapshot(self):
                return garment_studio_card.Snapshot(
                    body_name="Body", garment_name="Sleeve", has_flex_folds=self._has_flex,
                )

        class _FakeGameSrc:
            def snapshot(self):
                return game_dev_card.Snapshot(mesh_name="Floor")

        class _FakeLightSrc:
            def snapshot(self):
                return light_mixer_card.Snapshot()

        class _FakeFluidSrc:
            def snapshot(self):
                return v30_fluids_card.Snapshot(mesh_name="SnowGround")

        for lesson in lspec.BUILTIN_LESSONS:
            for step in lesson["steps"]:
                ctrl = step["highlight_control"]
                if not ctrl:
                    continue
                parsed = lspec.parse_control_spotlight(ctrl)
                entry = lspec.get_teachable_control(ctrl)
                self.assertIsNotNone(entry, f"Missing from TEACHABLE_CONTROLS: {ctrl}")
                ck, act = parsed["card_kind"], parsed["action"]
                if ck == "stylized_hair":
                    card = hair_card.HairCard(_FakeHairSrc())
                elif ck == "garment_studio":
                    card = garment_studio_card.GarmentStudioCard(_FakeGarmentSrc(has_flex=(act != "flex_quick_setup")))
                elif ck == "game_dev":
                    card = game_dev_card.GameDevCard(_FakeGameSrc())
                elif ck == "light_mixer":
                    card = light_mixer_card.LightMixerCard(_FakeLightSrc())
                elif ck == "v30_fluids":
                    card = v30_fluids_card.V30FluidsCard(_FakeFluidSrc())
                else:
                    self.fail(f"Unhandled card_kind {ck}")
                card.reveal_control(act, parsed["value"])
                plan = card.layout(VIEW, 1400, 1200, 1.0, card_kit.UiState())
                hit_acts = {a for _r, a, _v in plan.hits}
                self.assertIn(act, hit_acts, f"{ctrl} not found in {ck} hits after reveal_control: {sorted(hit_acts)}")

        # 11. Discovery parity & clean-room checks
        self.assertIn("stylized_hair_panel", action_signature_card._PRIORITY_PARAMS)
        self.assertNotIn("stylized_hair_panel", agent_catalog_data.ACTION_ROUTING_HINTS["mesh_to_hair_groom"].get("instead_of", ()))
        cat_all = agent_catalog_ux.search_action_catalog("stylized_hair_panel", scope="ACTION", limit=1, compact=True)
        ops_listed = cat_all["matches"][0].get("operations", ())
        self.assertEqual(len(ops_listed), 9, f"Expected all 9 ops un-truncated: {ops_listed}")
        self.assertTrue(lspec.suggest_teachable_controls("garment_studio:flex_folds_quick_setup"))
        # Zero third-party trademark leaks in shipped v4.1.0 modules
        for rel in ("learn_lessons_spec.py", "hair_panel_workflow_math.py", "agent_catalog_data_v410.py", "agent_discovery_guides_v410.py"):
            src_txt = (ADDON_PARENT / "angelo_agent" / rel).read_text(encoding="utf-8")
            self.assertNotIn("hairharpy", src_txt.lower(), f"Trademark leak in {rel}")


if __name__ == "__main__":
    unittest.main()
