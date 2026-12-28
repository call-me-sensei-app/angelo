# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Conform Decals & Live Procedural Weathering Studio."""

from __future__ import annotations

import suite_isolation  # noqa: F401  First: no real provider login (provider_isolation.py).

import math
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import decal_geometry as geo, decal_ops, decal_spec, decal_unfold as unfold  # noqa: E402
from angelo_agent.action_catalog import ACTION_SCHEMAS  # noqa: E402
from angelo_agent.action_v400_registry import v400_spec_rules  # noqa: E402
from angelo_agent.shader_emit_unreal import classify_ir_for_target  # noqa: E402
from angelo_agent.studios.weathering.presets import PRESET_SPECS, resolve_preset_knobs  # noqa: E402
from angelo_agent.studios.weathering.spec import (  # noqa: E402
    WEATHERING_OPS,
    WEATHERING_PRESETS,
    detect_dependency_cycle,
    validate_weathering_params,
)


def _make_cylinder(segs=32, radius=1.0, height=4.0, split_seam=False):
    tris = []
    for i in range(segs):
        a0 = 2.0 * math.pi * i / segs
        a1 = 2.0 * math.pi * (i + 1) / segs
        p00 = [radius * math.cos(a0), radius * math.sin(a0), -height / 2.0]
        p10 = [radius * math.cos(a1), radius * math.sin(a1), -height / 2.0]
        p11 = [radius * math.cos(a1), radius * math.sin(a1), height / 2.0]
        p01 = [radius * math.cos(a0), radius * math.sin(a0), height / 2.0]
        tris.append([p00, p10, p11])
        tris.append([p00, p11, p01])
    tris = np.array(tris, dtype=np.float64)
    tv = np.arange(len(tris) * 3, dtype=np.int64).reshape(-1, 3) if split_seam else None
    return tris, tv


def _make_cone(segs=32, r_bot=1.2, r_top=0.4, height=2.5):
    tris = []
    for i in range(segs):
        a0 = 2.0 * math.pi * i / segs
        a1 = 2.0 * math.pi * (i + 1) / segs
        p00 = [r_bot * math.cos(a0), r_bot * math.sin(a0), -height / 2.0]
        p10 = [r_bot * math.cos(a1), r_bot * math.sin(a1), -height / 2.0]
        p11 = [r_top * math.cos(a1), r_top * math.sin(a1), height / 2.0]
        p01 = [r_top * math.cos(a0), r_top * math.sin(a0), height / 2.0]
        tris.append([p00, p10, p11])
        tris.append([p00, p11, p01])
    return np.array(tris, dtype=np.float64)


def _make_sphere(u_segs=32, v_segs=16, radius=1.0):
    tris = []
    for iv in range(1, v_segs - 1):
        phi0 = math.pi * iv / v_segs
        phi1 = math.pi * (iv + 1) / v_segs
        for iu in range(u_segs):
            th0 = 2.0 * math.pi * iu / u_segs
            th1 = 2.0 * math.pi * (iu + 1) / u_segs
            p00 = [radius * math.sin(phi0) * math.cos(th0), radius * math.sin(phi0) * math.sin(th0), radius * math.cos(phi0)]
            p10 = [radius * math.sin(phi0) * math.cos(th1), radius * math.sin(phi0) * math.sin(th1), radius * math.cos(phi0)]
            p11 = [radius * math.sin(phi1) * math.cos(th1), radius * math.sin(phi1) * math.sin(th1), radius * math.cos(phi1)]
            p01 = [radius * math.sin(phi1) * math.cos(th0), radius * math.sin(phi1) * math.sin(th0), radius * math.cos(phi1)]
            # Outward winding: (p00, p01, p11), (p00, p11, p10)
            tris.append([p00, p01, p11])
            tris.append([p00, p11, p10])
    return np.array(tris, dtype=np.float64)


class ConformDecalMathTests(unittest.TestCase):
    def test_cylinder_exact_isometric_wraps_8_32_128(self):
        for segs in (8, 32, 128):
            tris, _ = _make_cylinder(segs, radius=1.0, height=4.0)
            rot = geo.frame((1.0, 0.0, 0.0), (1.0, 0.0, 0.0))
            chord = 2.0 * math.sin(math.pi / segs)
            for deg in (90, 180, 350):
                arc_w = segs * chord * (deg / 360.0)
                box = geo.box_matrix((1.0, 0.0, 0.0), rot, (arc_w, 1.0, 1.0))
                patch = geo.project(tris, box, 1e-3, max_angle=math.pi, projection="CONFORM", crease_angle=math.radians(75.0))
                self.assertFalse(patch.empty)
                self.assertGreater(patch.coverage, 0.999)
                self.assertLess(patch.unfold_report["max_stretch"], 1.0001)
                self.assertIsNotNone(patch.corner_uv)
                self.assertAlmostEqual(float(patch.corner_uv[:, 0].min()), 0.0, places=5)
                self.assertAlmostEqual(float(patch.corner_uv[:, 0].max()), 1.0, places=5)
                self.assertAlmostEqual(float(patch.corner_uv[:, 1].min()), 0.0, places=5)
                self.assertAlmostEqual(float(patch.corner_uv[:, 1].max()), 1.0, places=5)

    def test_cone_and_corrugated_sine_exact_arc_length(self):
        cone = _make_cone(32)
        slope_n = np.array([2.5, 0.0, 0.8])
        slope_n /= np.linalg.norm(slope_n)
        box_cone = geo.box_matrix((0.8, 0.0, 0.0), geo.frame((0.8, 0.0, 0.0), slope_n), (2.2, 1.0, 1.0))
        p_cone = geo.project(cone, box_cone, 1e-3, max_angle=math.pi, projection="CONFORM")
        self.assertGreater(p_cone.coverage, 0.99)
        self.assertLess(p_cone.unfold_report["max_stretch"], 1.0001)

        # Corrugated metal sheet: z = A sin(k x)
        nx, ny = 80, 4
        xs = np.linspace(-2.0, 2.0, nx + 1)
        ys = np.linspace(-1.0, 1.0, ny + 1)
        zs = 0.08 * np.sin(4.0 * math.pi * xs)
        tris = []
        for ix in range(nx):
            for iy in range(ny):
                p00, p10 = [xs[ix], ys[iy], zs[ix]], [xs[ix + 1], ys[iy], zs[ix + 1]]
                p11, p01 = [xs[ix + 1], ys[iy + 1], zs[ix + 1]], [xs[ix], ys[iy + 1], zs[ix]]
                tris.append([p00, p10, p11])
                tris.append([p00, p11, p01])
        tris = np.array(tris, dtype=np.float64)
        box_c = geo.box_matrix((0.0, 0.0, 0.0), geo.frame((0, 0, 0), (0, 0, 1)), (1.5, 0.8, 0.5))
        p_c = geo.project(tris, box_c, 1e-3, max_angle=math.pi, projection="CONFORM", crease_angle=math.radians(85.0))
        self.assertGreater(p_c.coverage, 0.999)
        self.assertLess(p_c.unfold_report["max_stretch"], 1.0001)
        # Geodesic width 1.5 m along ribs covers strictly less than 1.35 m Euclidean X!
        self.assertLess(float(p_c.surface[:, 0].max() - p_c.surface[:, 0].min()), 1.35)

    def test_sphere_cap_bounded_distortion(self):
        sph = _make_sphere(32, 16, radius=1.0)
        box = geo.box_matrix((1.0, 0.0, 0.0), geo.frame((1, 0, 0), (1, 0, 0)), (1.2, 1.2, 1.0))
        patch = geo.project(sph, box, 1e-3, max_angle=math.radians(110.0), projection="CONFORM")
        self.assertGreater(patch.coverage, 0.95)
        self.assertLess(patch.unfold_report["mean_stretch"], 1.25)
        self.assertLess(patch.unfold_report["max_stretch"], 1.85)

    def test_crease_stop_thin_wall_vs_crate_wrap(self):
        # 90-degree corner between top face (z=0) and side face (x=0, z in [-1, 0])
        tris = np.array([
            [[0, -1, 0], [1, -1, 0], [1, 1, 0]],
            [[0, -1, 0], [1, 1, 0], [0, 1, 0]],
            [[0, -1, 0], [0, 1, 0], [0, 1, -1]],
            [[0, -1, 0], [0, 1, -1], [0, -1, -1]],
        ], dtype=np.float64)
        box = geo.box_matrix((0.25, 0.0, 0.0), geo.frame((0.25, 0, 0), (0, 0, 1)), (1.0, 0.5, 0.5))
        p_stop = geo.project(tris, box, 1e-3, max_angle=math.pi, projection="CONFORM", crease_angle=math.radians(75.0))
        p_wrap = geo.project(tris, box, 1e-3, max_angle=math.pi, projection="CONFORM", crease_angle=math.radians(95.0))
        self.assertGreaterEqual(float(p_stop.surface[:, 2].min()), -1e-6)
        self.assertLess(float(p_wrap.surface[:, 2].min()), -0.2)
        self.assertGreater(p_wrap.coverage, 0.999)

    def test_split_uv_seam_and_disconnected_island_and_mirrored_decal(self):
        tris_s, tv_s = _make_cylinder(32, radius=1.0, height=4.0, split_seam=True)
        # Add a disconnected floating quad nearby: must NOT be reached by CONFORM unfold.
        island = np.array([
            [[1.05, -0.5, -0.5], [1.05, 0.5, -0.5], [1.05, 0.5, 0.5]],
            [[1.05, -0.5, -0.5], [1.05, 0.5, 0.5], [1.05, -0.5, 0.5]],
        ], dtype=np.float64)
        combined = np.concatenate((tris_s, island), axis=0)
        tv_comb = np.arange(len(combined) * 3, dtype=np.int64).reshape(-1, 3)
        box = geo.box_matrix((1.0, 0.0, 0.0), geo.frame((1, 0, 0), (1, 0, 0)), (math.pi, 1.0, 1.0))
        p = geo.project(combined, box, 1e-3, max_angle=math.pi, projection="CONFORM", tri_vertices=tv_comb)
        self.assertGreater(p.coverage, 0.999)
        self.assertTrue(np.all(p.face_triangle < len(tris_s)))

        # Mirrored decal box (negative X scale) keeps valid coverage, mirrored UVs, AND consistent cached reframe (G1).
        box_mir = box.copy()
        box_mir[:3, 0] *= -1.0
        p_mir = geo.project(tris_s, box_mir, 1e-3, max_angle=math.pi, projection="CONFORM", tri_vertices=tv_s)
        self.assertGreater(p_mir.coverage, 0.999)
        self.assertLess(p_mir.unfold_report["max_stretch"], 1.0001)
        adj_s = unfold.build_adjacency(tris_s, tri_vertices=tv_s)
        chart_m = unfold.unfold_chart(tris_s, box_mir, max_angle=math.pi, margin=0.5, adjacency=adj_s)
        box_mir2 = box_mir.copy()
        box_mir2[:3, 3] = np.array([math.cos(0.05) * 0.5, math.sin(0.05) * 0.5, 0.05])
        re_m = unfold.reframe_chart(chart_m, tris_s, box_mir2)
        self.assertIsNotNone(re_m)
        # Verify mirrored reframe V matches fresh mirrored unfold (no V-flip bug G1!).
        ch_fresh = unfold.unfold_chart(tris_s, box_mir2, max_angle=math.pi, margin=0.15, adjacency=adj_s)
        common = set(re_m[0].tolist()) & set(ch_fresh.tri_indices.tolist())
        self.assertTrue(len(common) > 0)
        ti_check = next(iter(common))
        uv_ref = re_m[1][int(np.where(re_m[0] == ti_check)[0][0])]
        uv_fr = ch_fresh.tri_uv[int(np.where(ch_fresh.tri_indices == ti_check)[0][0])]
        self.assertLess(float(np.max(np.abs(uv_ref - uv_fr))), 1e-3)

    def test_planar_golden_unchanged_and_chart_cache_hit(self):
        tris, _ = _make_cylinder(32, radius=1.0, height=4.0)
        rot = geo.frame((1.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        box = geo.box_matrix((1.0, 0.0, 0.0), rot, (0.8, 0.8, 0.8))
        p_def = geo.project(tris, box, 1e-3)
        p_exp = geo.project(tris, box, 1e-3, projection="PLANAR")
        self.assertTrue(np.array_equal(p_def.positions, p_exp.positions))
        self.assertTrue(np.array_equal(p_def.uv, p_exp.uv))

        adj = unfold.build_adjacency(tris)
        chart = unfold.unfold_chart(tris, geo.box_matrix((1, 0, 0), rot, (1.5, 1.0, 1.0)), margin=0.5, adjacency=adj)
        rot2 = geo.frame((1, 0, 0), (1, 0, 0), angle=0.25)
        box2 = geo.box_matrix((math.cos(0.1), math.sin(0.1), 0.1), rot2, (1.1, 0.8, 1.0))
        p_hit = geo.project(tris, box2, 1e-3, max_angle=math.pi, projection="CONFORM", adjacency=adj, chart=chart)
        self.assertTrue(p_hit.unfold_report["cache_hit"])
        self.assertGreater(p_hit.coverage, 0.999)

    def test_decal_spec_projection_validation(self):
        ok_c = decal_spec.validate({"decal": "warning_sign", "projection": "CONFORM", "angle": 175.0, "crease": 90.0})
        self.assertEqual(ok_c["projection"], "CONFORM")
        with self.assertRaises(decal_spec.Refused):
            decal_spec.validate({"decal": "warning_sign", "projection": "PLANAR", "angle": 120.0})
        with self.assertRaises(decal_spec.Refused):
            decal_spec.validate({"decal": "warning_sign", "projection": "CONFORM", "angle": 185.0})
        with self.assertRaises(decal_spec.Refused):
            decal_spec.validate({"decal": "warning_sign", "projection": "CONFORM", "crease": 200.0})
        # to_spec defaults angle to 175 in CONFORM when omitted.
        spec = decal_ops.to_spec({"decal": "warning_sign", "projection": "CONFORM"})
        self.assertEqual(spec["angle"], 175.0)
        # decal_spec.validate also defaults CONFORM -> 175.0, PLANAR -> 80.0.
        self.assertEqual(decal_spec.validate({"decal": "hazard_stripes", "projection": "CONFORM"})["angle"], 175.0)
        self.assertEqual(decal_spec.validate({"decal": "hazard_stripes", "projection": "PLANAR"})["angle"], 80.0)
        # bool values must be rejected for numeric fields.
        for bad_field in ("depth", "rotation", "opacity"):
            with self.assertRaises(decal_spec.Refused):
                decal_spec.validate({"decal": "warning_sign", bad_field: True})
        rec = decal_ops.placement_receipt({"decals": [{
            "name": "Decal", "item": "hazard_stripes", "layer": 0, "faces": 12, "coverage": 1.0,
            "projection": "CONFORM", "unfold_report": {"max_stretch": 1.001, "chart_triangles": 42},
        }]})
        self.assertEqual(rec["decals"][0]["projection"], "CONFORM")
        self.assertEqual(rec["decals"][0]["unfold_report"]["chart_triangles"], 42)

    def test_exact_aabb_prefilter_finds_large_triangle_past_dense_cluster(self):
        # Giant wall triangle contains origin (0,0,0) at distance 0, even though its centroid is far away (~6.7, -6.7).
        giant = np.array([[[-20.0, -20.0, 0.0], [20.0, -20.0, 0.0], [20.0, 20.0, 0.0]]], dtype=np.float64)
        # 100 tiny triangles sitting near (0.5, 0.0, 0.1) whose centroids are much closer to origin than giant's centroid.
        tiny = np.zeros((100, 3, 3), dtype=np.float64)
        for i in range(100):
            x0 = 0.4 + 0.002 * i
            tiny[i] = [[x0, 0.0, 0.1], [x0 + 0.01, 0.0, 0.1], [x0, 0.01, 0.1]]
        tris = np.concatenate((giant, tiny), axis=0)
        nrms = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        nrms /= np.maximum(np.linalg.norm(nrms, axis=1, keepdims=True), 1e-30)
        box = geo.box_matrix((0.0, 0.0, 0.0), geo.frame((0.0, 0.0, 0.0), (0.0, 0.0, 1.0)), (1.0, 1.0, 0.5))
        seed, _pt = unfold._find_seed_triangle(tris, nrms, box, -1.0)
        self.assertEqual(seed, 0, "Exact AABB prefilter must select the giant containing triangle")

    def test_out_of_margin_drag_builds_and_returns_fresh_chart(self):
        tris, _ = _make_cylinder(32, radius=1.0, height=4.0)
        rot = geo.frame((1.0, 0.0, 0.0), (1.0, 0.0, 0.0))
        adj = unfold.build_adjacency(tris)
        chart = unfold.unfold_chart(tris, geo.box_matrix((1, 0, 0), rot, (0.6, 0.6, 1.0)), margin=0.2, adjacency=adj)
        # Drag all the way to the opposite side (-1, 0, 0): guaranteed cache miss -> must return fresh built_chart.
        rot_far = geo.frame((-1.0, 0.0, 0.0), (-1.0, 0.0, 0.0))
        box_far = geo.box_matrix((-1.0, 0.0, 0.0), rot_far, (0.6, 0.6, 1.0))
        patch = geo.project(tris, box_far, 1e-3, max_angle=math.pi, projection="CONFORM", adjacency=adj, chart=chart)
        self.assertFalse(patch.empty)
        self.assertFalse(patch.unfold_report["cache_hit"])
        self.assertIsNotNone(patch.built_chart)
        self.assertGreater(patch.coverage, 0.99)


class WeatheringSpecAndDiscoveryTests(unittest.TestCase):
    def test_schema_and_rules_and_cycle_detection(self):
        self.assertIn("weathering_ops", ACTION_SCHEMAS)
        self.assertIn("weathering_ops", v400_spec_rules())
        self.assertEqual(len(WEATHERING_PRESETS), len(PRESET_SPECS))
        self.assertIn("RECIPE", WEATHERING_OPS)

        knobs = resolve_preset_knobs("POST_APOC_SHACK", {"rust": 0.42})
        self.assertAlmostEqual(knobs["rust"], 0.42)
        self.assertGreater(knobs["moss"], 0.5)

        with self.assertRaises(ValueError):
            validate_weathering_params({"operation": "ADD_MASKS", "target_objects": [], "contact_objects": []})
        with self.assertRaises(ValueError):
            validate_weathering_params({"operation": "ADD_MASKS", "target_objects": ["Wall"], "contact_objects": ["Wall"]})
        with self.assertRaises(ValueError) as g_err:
            validate_weathering_params({"operation": "ADD_MASKS", "target_objects": ["Floor"], "ground_object": "Floor"})
        self.assertIn("WT_SELF_IN_CONTACTS", str(g_err.exception))
        with self.assertRaises(ValueError):
            validate_weathering_params({"operation": "SCATTER_AROUND", "target_objects": ["Wall"], "scatter_assets": []})
        with self.assertRaises(ValueError):
            validate_weathering_params({"operation": "GROW_AROUND", "target_objects": ["Wall"], "growth_mode": "NONE"})
        # S1: schema defaults for preset-driven overrides must be None so validated agent calls honor preset values.
        w_props = ACTION_SCHEMAS["weathering_ops"]["properties"]
        for k in ("ground_height_m", "contact_radius_m", "drip_length_m", "slope_up_deg", "growth_mode", "dent_depth_m", "erosion"):
            self.assertIsNone(w_props[k].get("default"), f"Schema default for {k} must be None so presets apply")
        # D2: weathering alias preserves both weathering_ops and image_to_pbr.
        from angelo_agent.agent_catalog_data import ACTION_ALIASES
        self.assertIn("weathering_ops", ACTION_ALIASES["weathering"])
        self.assertIn("image_to_pbr", ACTION_ALIASES["weathering"])

        self.assertIsNone(detect_dependency_cycle({"A": {"B"}, "B": {"C"}, "C": set()}))
        self.assertIsNotNone(detect_dependency_cycle({"A": {"B"}, "B": {"A"}}))
        self.assertIsNotNone(detect_dependency_cycle({"A": {"B"}, "B": {"C"}, "C": {"A"}}))

    def test_shader_translate_marks_weathering_group_for_bake(self):
        ir = {
            "nodes": {"g1": {"type": "GROUP", "props": {"group_name": "Angelo_Weathering_Shader"}}},
            "links": (),
            "socket_fidelity": {"base_color": "native", "roughness": "native", "metallic": "native"},
        }
        cls = classify_ir_for_target(ir, "UE5")
        self.assertEqual(cls["socket_classes"]["base_color"], "BAKED")
        self.assertIn("base_color", cls["bake_needed"])

    def test_pbr_paint_card_weathering_tab_deep_link(self):
        from angelo_agent import decal_card, pbr_paint_card

        class _StubSource:
            def __init__(self):
                self.calls = []
                self.snap = pbr_paint_card.Snapshot(object_name="Shack_Walls")
            def snapshot(self):
                return self.snap
            def apply(self, action, preset, host=None, params=None):
                self.calls.append((action, preset, params))
                return (True, "success", "OK", "")

        class _StubHost:
            def redraw(self):
                pass
            def close(self, _how):
                pass

        src = _StubSource()
        card = pbr_paint_card.PbrPaintCard(src)
        card.select_target_tab("weathering")
        self.assertEqual(card.active_tab, "WEATHERING")
        # Switching preset auto-fills preset knob/shell defaults!
        card.act("w_preset", "MOSSY_RUIN", _StubHost())
        self.assertAlmostEqual(card.w_moss, PRESET_SPECS["MOSSY_RUIN"]["knobs"]["moss"], places=3)
        self.assertAlmostEqual(card.w_dent, PRESET_SPECS["MOSSY_RUIN"]["shell"]["dent_depth_m"], places=4)

        card.act("w_preset", "POST_APOC_SHACK", _StubHost())
        card.act("w_toggle_layers", None, _StubHost())
        self.assertTrue(card.w_show_layers)
        card.act("w_bake_mode", "PBR", _StubHost())
        card.act("w_bake_res", "1024", _StubHost())
        # Ground/Contact assignment from active mesh.
        src.snap = pbr_paint_card.Snapshot(object_name="Terrain")
        card.act("w_set_ground", None, _StubHost())
        self.assertEqual(card.w_ground, "Terrain")
        src.snap = pbr_paint_card.Snapshot(object_name="Shack_Walls")
        card.act("w_apply_recipe", None, _StubHost())
        self.assertEqual(len(src.calls), 1)
        self.assertEqual(src.calls[0][0], "w_apply_recipe")
        self.assertEqual(src.calls[0][2]["w_preset"], "POST_APOC_SHACK")
        self.assertEqual(src.calls[0][2]["w_ground"], "Terrain")
        self.assertEqual(src.calls[0][2]["w_bake_mode"], "PBR")

        # Live zero-recompile slider scrubbing when object is already weathered!
        src.snap = pbr_paint_card.Snapshot(
            object_name="WeatheredCrate", w_applied=True, w_preset="URBAN_GRIME",
            w_strength=0.75, w_grime=0.9, w_ground="Floor",
        )
        card.version()
        self.assertAlmostEqual(card.w_strength, 0.75, places=3)
        self.assertEqual(card.w_ground, "Floor")
        card.act("slider_inc", "w_strength", _StubHost())
        self.assertEqual(src.calls[-1][0], "w_live_knob")
        self.assertAlmostEqual(src.calls[-1][2]["w_strength"], 0.80, places=3)

        # DecalCard Conform Wrap Angle & Crease Stop sliders!
        dc = decal_card.DecalCard("Pipe", 0, False, lambda *_: None, lambda *_: None, lambda *_: None)
        dc.act("projection", "CONFORM", _StubHost())
        self.assertEqual(dc.angle, 175.0)
        dc.act("slider_dec", "angle", _StubHost())
        self.assertEqual(dc.angle, 170.0)
        dc.act("slider_inc", "crease", _StubHost())
        self.assertEqual(dc.crease, 80.0)


if __name__ == "__main__":
    unittest.main()
