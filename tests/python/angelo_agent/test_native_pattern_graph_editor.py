# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python host tests for KES directional fabrics, garment_pattern_graph schema/templates & 2D Pattern CAD Editor."""

import suite_isolation  # noqa: F401

import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADDONS_CORE = HERE.parents[2] / "scripts/addons_core"
sys.path.insert(0, str(ADDONS_CORE))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_v300_registry,
    cloth_fabric_kes,
    cloth_fabric_library,
    garment_pattern_editor as gpe,
    garment_pattern_editor_layout as gpel,
    garment_pattern_graph_spec as gspec,
    garment_pattern_templates as gtmpl,
    garment_studio_card as gcard,
    input_policy,
    learn_routes_v300,
    studio_command_palette,
)


class _DummyView:
    _font = _mono = 0

    def measure(self, text, size, _font=0):
        return len(str(text)) * 0.56 * float(size)

    def wrap(self, text, _width, _size, _font=0):
        return [(str(text), None)]


class _DummySource:
    def snapshot(self):
        return gcard.Snapshot(body_name="AvatarBody", garment_name="Pullover_Hoodie", tri_count=3200)

    def apply(self, action, _opts, _host):
        return True, gcard.INFO_KIND, "ok:" + action, ""


class TestClothFabricKES(unittest.TestCase):
    def test_all_16_presets_have_linear_and_nonlinear_kes_profiles(self):
        self.assertEqual(len(cloth_fabric_library.FABRIC_PRESETS), 16)
        for preset in cloth_fabric_library.FABRIC_PRESETS:
            lin = cloth_fabric_kes.resolve_directional_fabric(preset, behavior="LINEAR")
            nl = cloth_fabric_kes.resolve_directional_fabric(preset, behavior="NON_LINEAR")
            self.assertEqual(lin["behavior"], "LINEAR")
            self.assertEqual(lin["nonlinear_beta"], 0.0)
            self.assertEqual(lin["bend_nonlinear"], 0.0)
            self.assertEqual(nl["behavior"], "NON_LINEAR")
            self.assertGreater(nl["nonlinear_beta"], 0.0)
            self.assertGreater(nl["stretch_warp_nm"], 0.0)
            self.assertGreater(nl["stretch_weft_nm"], 0.0)
            self.assertGreater(nl["shear_nm"], 0.0)
            ku, kv, ks, beta = cloth_fabric_kes.solver_ortho_tuple(nl)
            self.assertGreater(ku, 0.0)
            self.assertGreater(kv, 0.0)
            self.assertGreater(ks, 0.0)
            self.assertGreater(beta, 0.0)
            bw, bf, bb = cloth_fabric_kes.solver_bend_ratios(nl)
            self.assertGreater(bw, 0.0)
            self.assertGreater(bf, 0.0)
            self.assertGreater(bb, 0.0)
            self.assertGreater(cloth_fabric_kes.solver_bend_base_gain(nl), 0.0)

    def test_linear_anisotropy_ratio_and_shear_floor(self):
        fab = cloth_fabric_kes.resolve_directional_fabric(
            "SILK_CHIFFON", behavior="NON_LINEAR",
            overrides={"stretch_warp_nm": 800.0, "stretch_weft_nm": 200.0, "shear_nm": 4.0},
        )
        self.assertAlmostEqual(fab["shear_nm"], 4.0, places=3)
        ku, kv, ks, _beta = cloth_fabric_kes.solver_ortho_tuple(fab)
        # (k_weft_u, k_warp_v, k_shear, beta): vertical V (warp=800) / horizontal U (weft=200) must preserve exact 4:1 ratio!
        self.assertAlmostEqual(kv / ku, 4.0, delta=0.05)
        self.assertLess(ks, ku)
        # Bend ratios must be pure normalized ratios centered near 1.0 (separate from solver_bend_base_gain).
        bw, bf, _bb = cloth_fabric_kes.solver_bend_ratios(fab)
        self.assertAlmostEqual(0.5 * (bw + bf), 1.0, delta=0.35)

    def test_panel_fabrics_storage_roundtrip_and_bounds(self):
        bag = {}
        fab = cloth_fabric_kes.resolve_directional_fabric(
            "RIB_KNIT", behavior="NON_LINEAR", overrides={"gsm": 99999.0, "puckering": 2.0, "elastic_shrink": 0.92},
        )
        self.assertEqual(fab["gsm"], cloth_fabric_kes.DIRECTIONAL_BOUNDS["gsm"][1])
        self.assertEqual(fab["puckering"], 1.0)
        self.assertAlmostEqual(fab["elastic_shrink"], 0.92, places=3)
        cloth_fabric_kes.write_panel_fabrics(bag, {"Cuff_L": fab})
        restored = cloth_fabric_kes.read_panel_fabrics(bag)
        self.assertIn("Cuff_L", restored)
        self.assertEqual(restored["Cuff_L"]["fabric_preset"], "RIB_KNIT")


class TestPatternGraphSchemaAndTemplates(unittest.TestCase):
    def test_schema_registered_in_catalog_routes_holding_and_palette(self):
        self.assertIn("garment_pattern_graph", action_catalog.ACTION_SCHEMAS)
        self.assertIn("garment_pattern_graph", learn_routes_v300.V300_ANGELO_ROUTES)
        self.assertIn("angelo.garment_pattern_editor", input_policy.HOLDING_TOOLS)
        hits = studio_command_palette.search_studio_commands("pattern cad")
        self.assertTrue(any(h["id"] == "pattern_cad" for h in hits))

    def test_valid_and_invalid_operations_including_alias_and_sparse_edit(self):
        sc_h = "scn_0001"
        valid_tmpl = action_catalog.validate_operation({
            "kind": "garment_pattern_graph",
            "target": sc_h,
            "parameters": {
                "operation": "PRESET_TEMPLATE",
                "template": "PULLOVER_HOODIE",
                "body_object": "obj_001",
                "alias": "hoodie",
                "simulate": True,
                "sim_frames": 12,
            },
        })
        self.assertEqual(valid_tmpl["parameters"]["template"], "PULLOVER_HOODIE")
        self.assertEqual(valid_tmpl["parameters"]["alias"], "hoodie")
        self.assertEqual(action_v300_registry.v300_references(valid_tmpl), ["obj_001"])

        # Sparse EDIT_PANEL must NOT inject defaults for unstated fields like fabric_preset or placement!
        sparse_edit = action_catalog.validate_operation({
            "kind": "garment_pattern_graph",
            "target": sc_h,
            "parameters": {
                "operation": "EDIT_PANEL",
                "garment_object": "obj_002",
                "panels": [{"id": "Front", "grain_angle_deg": 15.0}],
            },
        })
        self.assertEqual(sparse_edit["parameters"]["panels"], [{"id": "Front", "grain_angle_deg": 15.0}])

        # DELETE_PANEL & EDIT_SEAM & reversed="AUTO" & INSPECT detail="COMPACT"
        action_catalog.validate_operation({
            "kind": "garment_pattern_graph", "target": sc_h,
            "parameters": {"operation": "DELETE_PANEL", "garment_object": "obj_002", "panel_id": "Kangaroo_Pocket"},
        })
        action_catalog.validate_operation({
            "kind": "garment_pattern_graph", "target": sc_h,
            "parameters": {"operation": "EDIT_SEAM", "garment_object": "obj_002", "seam_id": "s1",
                           "seams": [{"id": "s1", "panel_a": "Front", "edge_a": [0, 1], "panel_b": "Back", "edge_b": [0, 1], "reversed": "AUTO"}]},
        })
        action_catalog.validate_operation({
            "kind": "garment_pattern_graph", "target": sc_h,
            "parameters": {"operation": "INSPECT", "garment_object": "obj_002", "detail": "COMPACT"},
        })

        # Refusal / validation errors.
        for bad_params in (
            {"operation": "BUILD", "panels": []},
            {"operation": "SIMULATE"},
            {"operation": "SNAPSHOT", "garment_object": "obj_002", "snapshot_mode": "SAVE"},
            {"operation": "SIMULATE", "garment_object": "obj_001", "body_object": "obj_001"},
            {"operation": "DELETE_PANEL", "garment_object": "obj_002"},
        ):
            with self.assertRaises(ValueError):
                action_catalog.validate_operation({"kind": "garment_pattern_graph", "target": sc_h, "parameters": bad_params})

    def test_all_four_starter_templates_connected_and_valid(self):
        expected_panels = {"PULLOVER_HOODIE": 11, "TAILORED_JACKET": 6, "PLEATED_DRESS": 4, "CARGO_PANTS": 6}
        for tmpl, exp_n in expected_panels.items():
            g = gtmpl.build_template_graph(tmpl)
            check = gtmpl.validate_pattern_graph_structure(g)
            self.assertEqual(check["errors"], [], f"{tmpl} validation errors: {check}")
            self.assertEqual(check["connected_components"], 1, f"{tmpl} must be 1 connected garment: {check}")
            summary = gtmpl.inspect_pattern_graph_summary(g)
            self.assertEqual(summary["panel_count"], exp_n)
            self.assertEqual(summary["connected_components"], 1)
            self.assertTrue(len(summary["seams"]) >= 4)
            for pinfo in summary["panels"]:
                self.assertGreater(pinfo["area_cm2"], 10.0)
                self.assertGreaterEqual(len(pinfo["outline_mm"]), 4)
        dress = gtmpl.build_template_graph("PLEATED_DRESS")
        self.assertGreaterEqual(sum(1 for s in dress["seams"] if s.get("seam_kind") == "FOLD"), 6)
        pants = gtmpl.build_template_graph("CARGO_PANTS")
        self.assertTrue(any(p.get("placement") == "POCKET_LEG_L" for p in pants["panels"]))


class TestPatternEditorStateAndCard(unittest.TestCase):
    def test_editor_ltr_rtl_compact_layout_no_overlap(self):
        for w, h, sc in ((1440, 900, 1.0), (960, 540, 1.5), (1280, 720, 1.25)):
            for rtl in (False, True):
                ly = gpel.editor_layout(w, h, sc, rtl=rtl)
                top_rects = list(ly["tools"].values()) + [ly["template_btn"], ly["cancel_btn"], ly["apply_btn"]]
                # Check zero horizontal overlap among all top bar buttons!
                for i in range(len(top_rects)):
                    x0, _y0, rw0, _rh0 = top_rects[i]
                    for j in range(i + 1, len(top_rects)):
                        x1, _y1, rw1, _rh1 = top_rects[j]
                        self.assertFalse(x0 + rw0 > x1 + 0.5 and x1 + rw1 > x0 + 0.5,
                                         f"Top bar overlap at {w}x{h} s={sc} rtl={rtl}: {top_rects[i]} vs {top_rects[j]}")
                # Top clearance keeps pane below Blender's 3D viewport header.
                self.assertLessEqual(ly["pane"][1] + ly["pane"][3], h - 30.0 * sc)

    def test_non_overlapping_canvas_and_ear_clipping_and_seam_remapping(self):
        st = gpe.PatternEditorState(template="PULLOVER_HOODIE")
        # Front pocket must not overlap Front torso on the 2D drafting sheet!
        front = next(p for p in st.panels() if p["id"] == "Front")
        pocket = next(p for p in st.panels() if p["id"] == "Kangaroo_Pocket")
        fx0, fy0, fx1, fy1 = gpel.panel_bounds_mm([[q[0] + front["canvas_pos_mm"][0], q[1] + front["canvas_pos_mm"][1]] for q in front["outline_mm"]])
        px0, py0, px1, py1 = gpel.panel_bounds_mm([[q[0] + pocket["canvas_pos_mm"][0], q[1] + pocket["canvas_pos_mm"][1]] for q in pocket["outline_mm"]])
        self.assertTrue(px1 < fx0 or px0 > fx1 or py1 < fy0 or py0 > fy1, "Pocket overlaps Front on 2D sheet")

        # Ear clipping on concave L-shape must equal exact area (30000 vs convex 40000).
        l_poly = [(0.0, 0.0), (200.0, 0.0), (200.0, 100.0), (100.0, 100.0), (100.0, 200.0), (0.0, 200.0)]
        tris = gpel.triangulate_polygon_2d(l_poly)
        self.assertEqual(len(tris), 4 * 3)
        tri_area = sum(0.5 * abs((tris[i + 1][0] - tris[i][0]) * (tris[i + 2][1] - tris[i][1]) -
                                 (tris[i + 2][0] - tris[i][0]) * (tris[i + 1][1] - tris[i][1]))
                       for i in range(0, len(tris), 3))
        self.assertAlmostEqual(tri_area, 30000.0, places=3)

        # Multi-edge seam polyline must follow outline indices, never skipping intermediate corners.
        self.assertEqual(gpel.seam_edge_polyline_indices(8, [3, 7]), [3, 4, 5, 6, 7])

        # Seam index remapping + Undo/Redo on vertex insert & delete.
        ly = gpe.editor_layout(1440, 900, 1.0)
        st.fit_view(ly["canvas"])
        seam_before = [dict(s) for s in st.seams() if s["panel_a"] == "Front" or s["panel_b"] == "Front"]
        v0 = st.world_mm_to_canvas(st.panel_world_outline_mm(0)[0], ly["canvas"])
        st.insert_vertex_on_edge(0, 0, v0[0] + 15.0, v0[1], ly["canvas"])
        # Any seam endpoint >= 1 on Front must have incremented by 1!
        for sb, sa in zip(seam_before, [s for s in st.seams() if s["panel_a"] == "Front" or s["panel_b"] == "Front"]):
            if sb["panel_a"] == "Front" and not sb.get("internal_line_a"):
                if sb["edge_a"][0] >= 1:
                    self.assertEqual(sa["edge_a"][0], sb["edge_a"][0] + 1)
        self.assertTrue(st.undo())
        self.assertEqual([s["edge_a"] for s in st.seams() if s["panel_a"] == "Front"], [s["edge_a"] for s in seam_before if s["panel_a"] == "Front"])
        self.assertTrue(st.redo())

    def test_editor_tools_seam_kind_and_card_integration(self):
        ly_ltr = gpe.editor_layout(1440, 900, 1.0, rtl=False)
        st = gpe.PatternEditorState(template="PULLOVER_HOODIE")
        st.fit_view(ly_ltr["canvas"])
        s_before = len(st.seams())
        self.assertIsNone(st.click_sew_edge(0, 1))
        seam = st.click_sew_edge(1, 2)
        self.assertIsNotNone(seam)
        self.assertEqual(len(st.seams()), s_before + 1)
        self.assertEqual(st.cycle_selected_seam_kind(), "ZIPPER")
        self.assertTrue(st.delete_selected_seam())
        self.assertEqual(len(st.seams()), s_before)

        # Authored-only fabric overrides: switching preset must NOT leak previous preset's stiffnesses!
        st.set_active_fabric(fabric_preset="COTTON_FLEECE")
        f1 = st.set_active_fabric(fabric_preset="SILK_CHIFFON")
        self.assertAlmostEqual(f1["gsm"], 42.0, delta=15.0)

        self.assertIn("pattern_editor", gcard.GarmentStudioCard.scene_actions)
        card = gcard.GarmentStudioCard(_DummySource())
        b = card._build(_DummyView(), 1.0, 1280, None, _DummySource().snapshot(), folded=False)
        self.assertIn("pattern_editor", {h[4] for h in b.hits if len(h) >= 5})

    def test_no_numpy_ok_modules_import_without_numpy(self):
        code = (
            "import sys\n"
            "sys.modules['numpy'] = None\n"
            f"sys.path.insert(0, {str(ADDONS_CORE)!r})\n"
            "for m in ('cloth_fabric_kes', 'deformable_native_ctypes', 'garment_pattern_graph_spec', "
            "'garment_pattern_templates', 'garment_pattern_editor_layout', 'garment_pattern_editor'):\n"
            "    __import__('angelo_agent.' + m)\n"
            "print('NO_NUMPY_IMPORT_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK failed:\n{proc.stderr}")
        self.assertIn("NO_NUMPY_IMPORT_OK", proc.stdout)

    def test_force_grab_state_and_deformable_schema_params(self):
        st = gpe.PatternEditorState(template="PULLOVER_HOODIE")
        self.assertEqual(st.grab_max_force_n, 2.0)
        self.assertFalse(st.grab_active)
        op = action_catalog.validate_operation({
            "kind": "deformable_physics_sim",
            "target": "obj_001",
            "parameters": {
                "operation": "SIMULATE_TIMELINE", "substeps": 20, "iterations": 15,
                "attach_max_force_n": 2.0, "chebyshev_rho": 0.96, "strain_limit": 1.08, "crossing_repair": True,
            },
        })
        self.assertAlmostEqual(op["parameters"]["attach_max_force_n"], 2.0)


if __name__ == "__main__":
    unittest.main()
