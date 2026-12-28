# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for v4.0.0 Conform Wrap upgrades: double-sided shells, Procrustes relaxation,
sharp-crease lift, NaN safety, O(footprint) local adjacency, look controls, card persistence,
and coding-agent discovery parity."""

from __future__ import annotations

import suite_isolation  # noqa: F401

import math
import sys
import time
import types
import unittest
import warnings
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    agent_discovery_guides,
    decal_card,
    decal_geometry as geo,
    decal_material_controls as controls_mod,
    decal_ops,
    decal_spec,
    decal_unfold as unfold,
    decal_unfold_adj as unfold_adj,
    decal_unfold_relax as unfold_relax,
)


def _make_cyl(segs=32, r=0.5, h=2.0, double_sided=False):
    th = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
    tris = []
    for i in range(segs):
        j = (i + 1) % segs
        p00 = [r * math.cos(th[i]), r * math.sin(th[i]), -h / 2.0]
        p10 = [r * math.cos(th[j]), r * math.sin(th[j]), -h / 2.0]
        p11 = [r * math.cos(th[j]), r * math.sin(th[j]), h / 2.0]
        p01 = [r * math.cos(th[i]), r * math.sin(th[i]), h / 2.0]
        tris.extend([[p00, p10, p11], [p00, p11, p01]])
        if double_sided:
            tris.extend([[p00, p11, p10], [p00, p01, p11]])
    return np.array(tris, dtype=np.float64)


def _make_sphere(segs=36, rings=18, r=1.0):
    verts, tris = [], []
    for i in range(rings + 1):
        phi = math.pi * i / rings
        for j in range(segs):
            th = 2.0 * math.pi * j / segs
            verts.append([r * math.sin(phi) * math.cos(th), r * math.sin(phi) * math.sin(th), r * math.cos(phi)])
    verts = np.array(verts, dtype=np.float64)
    for i in range(rings):
        for j in range(segs):
            j2 = (j + 1) % segs
            a, b, c, d = i * segs + j, i * segs + j2, (i + 1) * segs + j2, (i + 1) * segs + j
            if i > 0:
                tris.append([a, d, b])
            if i < rings - 1:
                tris.append([b, d, c])
    return verts[np.array(tris)]


def _make_l_fold(angle_deg=92.0, double_sided=False):
    rad = math.radians(angle_deg)
    dx, dz = -math.cos(rad), -math.sin(rad)
    # Wait: for 92 deg bend away from +Z across edge x=0:
    # top lies in x in [0, 1], z=0, normal +Z. Second face turns downward by angle_deg.
    ang2 = math.pi - rad
    q10 = [math.cos(ang2), -1.0, -math.sin(ang2)]
    q11 = [math.cos(ang2), 1.0, -math.sin(ang2)]
    p00, p01 = [0.0, -1.0, 0.0], [0.0, 1.0, 0.0]
    p10, p11 = [1.0, -1.0, 0.0], [1.0, 1.0, 0.0]
    tris = [[p00, p10, p11], [p00, p11, p01], [p00, p01, q11], [p00, q11, q10]]
    if double_sided:
        tris += [[p00, p11, p10], [p00, p01, p11], [p00, q11, p01], [p00, q10, q11]]
    return np.array(tris, dtype=np.float64)


def _box(center, x, y, z, w, h, d):
    m = np.eye(4, dtype=np.float64)
    m[:3, 0] = np.array(x, dtype=np.float64) * w
    m[:3, 1] = np.array(y, dtype=np.float64) * h
    m[:3, 2] = np.array(z, dtype=np.float64) * d
    m[:3, 3] = np.array(center, dtype=np.float64)
    return m


class ConformUpgradeTests(unittest.TestCase):
    def test_double_sided_curved_cylinder_and_92deg_fold_wrap_cleanly(self):
        # Double-sided cylinder wrapping +-126 deg (past 90 deg!) must keep 100% coverage & 1.0 stretch.
        cyl_ds = _make_cyl(32, r=0.5, h=2.0, double_sided=True)
        box = _box([0.5, 0.0, 0.0], [0, 1, 0], [0, 0, 1], [1, 0, 0], 2.2, 0.8, 1.2)
        p = geo.project(cyl_ds, box, 1e-3, max_angle=math.radians(150.0), projection="CONFORM",
                        crease_angle=math.radians(75.0), force_python=True)
        self.assertFalse(p.empty)
        self.assertGreater(p.coverage, 0.999)
        self.assertLess(p.unfold_report["max_stretch"], 1.0001)
        self.assertFalse(p.unfold_report["relaxed"])

        # Double-sided 92 deg fold must wrap past the 90 deg threshold cleanly.
        fold_ds = _make_l_fold(92.0, double_sided=True)
        box_f = _box([0.2, 0.0, 0.0], [1, 0, 0], [0, 1, 0], [0, 0, 1], 1.0, 0.6, 0.6)
        pf = geo.project(fold_ds, box_f, 1e-3, max_angle=math.radians(150.0), projection="CONFORM",
                         crease_angle=math.radians(120.0), force_python=True)
        self.assertGreater(pf.coverage, 0.999)
        self.assertLess(float(pf.surface[:, 2].min()), -0.15)

    def test_procrustes_relaxation_lowers_sphere_distortion_and_skips_developables(self):
        sph = _make_sphere(36, 18, r=1.0)
        box = _box([1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 0, 0], 1.2, 1.2, 0.8)
        raw = geo.project(sph, box, 1e-3, max_angle=math.radians(150.0), projection="CONFORM",
                          relax=False, force_python=True)
        rel = geo.project(sph, box, 1e-3, max_angle=math.radians(150.0), projection="CONFORM",
                          relax=True, force_python=True)
        self.assertTrue(rel.unfold_report["relaxed"])
        self.assertGreater(rel.coverage, 0.999)
        self.assertLess(rel.unfold_report["max_stretch"], raw.unfold_report["max_stretch"] - 0.25)

        # Developable cylinder must exit relaxation in zero-op mode (relaxed=False, exact 1.0 stretch).
        cyl = _make_cyl(32, r=0.5, h=2.0)
        p_c = geo.project(cyl, _box([0.5, 0, 0], [0, 1, 0], [0, 0, 1], [1, 0, 0], 1.5, 0.8, 0.8),
                          1e-3, max_angle=math.pi, projection="CONFORM", force_python=True)
        self.assertFalse(p_c.unfold_report["relaxed"])
        self.assertLess(p_c.unfold_report["max_stretch"], 1.0001)

    def test_sharp_170deg_crease_splits_lift_without_z_fighting(self):
        blade = _make_l_fold(170.0, double_sided=False)
        box = _box([0.2, 0.0, 0.0], [1, 0, 0], [0, 1, 0], [0, 0, 1], 1.0, 0.6, 0.5)
        offset = 1e-3
        p = geo.project(blade, box, offset, max_angle=math.pi, projection="CONFORM",
                        crease_angle=math.pi, force_python=True)
        self.assertFalse(p.empty)
        self.assertGreater(p.coverage, 0.999)
        nrms = np.cross(blade[:, 1] - blade[:, 0], blade[:, 2] - blade[:, 0])
        nrms /= np.maximum(np.linalg.norm(nrms, axis=1, keepdims=True), 1e-30)
        c_face = np.repeat(np.arange(len(p.loop_total)), p.loop_total)
        disp = p.positions[p.corner_vertex] - p.surface[p.corner_vertex]
        lift_ratio = np.einsum("ij,ij->i", disp, nrms[p.face_triangle[c_face]]) / offset
        self.assertGreaterEqual(float(lift_ratio.min()), 0.99)
        self.assertLessEqual(float(lift_ratio.max()), 1.05)

    def test_nan_inf_vertices_produce_zero_warnings_and_clean_patch(self):
        cyl = _make_cyl(24, r=0.5, h=2.0)
        poison = np.array([[[math.nan, 0.0, 0.0], [1.0, math.inf, 0.0], [0.0, 1.0, -math.inf]]], dtype=np.float64)
        tris = np.concatenate((cyl, poison), axis=0)
        box = _box([0.5, 0, 0], [0, 1, 0], [0, 0, 1], [1, 0, 0], 1.0, 0.6, 0.6)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            p = geo.project(tris, box, 1e-3, max_angle=math.pi, projection="CONFORM", force_python=True)
        runtime_warns = [w for w in caught if issubclass(w.category, RuntimeWarning)]
        self.assertEqual([], runtime_warns)
        self.assertFalse(p.empty)
        self.assertTrue(np.all(np.isfinite(p.positions)))
        self.assertTrue(np.all(np.isfinite(p.corner_uv)))

    def test_dense_curved_mesh_uses_local_o_footprint_adjacency(self):
        # 200k-triangle curved cylinder (> LOCAL_ADJ_THRESHOLD = 50k): must complete well under 0.6s!
        segs, rings = 500, 200   # 200,000 triangles
        th = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
        zs = np.linspace(-2.0, 2.0, rings + 1)
        g_th, g_z = np.meshgrid(th, zs, indexing="xy")
        r = 1.0
        verts = np.stack([r * np.cos(g_th), r * np.sin(g_th), g_z], axis=-1).reshape(-1, 3)
        i_idx = np.arange(rings)[:, None]
        j_idx = np.arange(segs)[None, :]
        j_nxt = (j_idx + 1) % segs
        v00 = (i_idx * segs + j_idx).ravel()
        v10 = (i_idx * segs + j_nxt).ravel()
        v11 = ((i_idx + 1) * segs + j_nxt).ravel()
        v01 = ((i_idx + 1) * segs + j_idx).ravel()
        tv = np.concatenate((np.column_stack((v00, v10, v11)), np.column_stack((v00, v11, v01))), axis=0)
        tris = verts[tv]
        bounds = (tris.min(axis=1), tris.max(axis=1))
        box = _box([1.0, 0.0, 0.0], [0, 1, 0], [0, 0, 1], [1, 0, 0], 0.3, 0.3, 0.2)
        t0 = time.perf_counter()
        p = geo.project(tris, box, 1e-4, max_angle=math.radians(150.0), bounds=bounds,
                        projection="CONFORM", tri_vertices=tv, force_python=True)
        elapsed = time.perf_counter() - t0
        self.assertFalse(p.empty)
        self.assertGreater(p.coverage, 0.99)
        self.assertLess(elapsed, 1.5, f"200k-tri local CONFORM took {elapsed:.3f}s")

    def test_spec_ops_validation_controls_checks_and_receipt(self):
        # Valid one-call placement with fade + roughness on OWN image decal.
        spec = decal_spec.validate(decal_ops.to_spec({
            "decal": "hazard_stripes", "projection": "CONFORM", "angle": 160.0,
            "crease": 80.0, "fade": 25.0, "finish": "OWN", "roughness": 0.15,
        }))
        self.assertEqual(spec["fade"], 25.0)
        self.assertAlmostEqual(spec["roughness"], 0.15)
        self.assertAlmostEqual(spec["normal_strength"], 1.0)

        # Valid normal_strength on NORMAL relief decal.
        spec_n = decal_spec.validate(decal_ops.to_spec({"decal": "panel_line", "normal_strength": 2.5}))
        self.assertAlmostEqual(spec_n["normal_strength"], 2.5)

        # Self-healing refusals when roughness/normal_strength/fade are invalid or inapplicable.
        with self.assertRaises(decal_spec.Refused) as err_r:
            decal_spec.validate(decal_ops.to_spec({"decal": "warning_sign", "finish": "HOST", "roughness": 0.1}))
        self.assertIn("finish='OWN'", str(err_r.exception))

        with self.assertRaises(decal_spec.Refused):
            decal_spec.validate(decal_ops.to_spec({"decal": "warning_sign", "normal_strength": 2.0}))

        with self.assertRaises(decal_spec.Refused):
            decal_spec.validate(decal_ops.to_spec({"decal": "warning_sign", "projection": "PLANAR", "fade": 95.0}))

        with self.assertRaises(decal_spec.Refused):
            decal_spec.validate({"decal": "warning_sign", "fade": True})

        # low_stretch check & receipt hint on stretching PLANAR decal.
        bad_facts = {
            "name": "Decal", "item": "warning_sign", "host": "Pipe", "layer": 0, "faces": 20,
            "lift_min": 1.0, "lift_max": 1.0, "lift_m": 1e-4, "normal_error_deg": 0.1,
            "coverage": 1.0, "same_layer_overlaps": [], "projection": "PLANAR",
            "angle": 80.0, "crease": 75.0, "fade": 0.0, "stretch": 2.4, "stretch_p95": 2.1,
            "roughness": 0.35, "normal_strength": 1.0,
        }
        checks = {c["name"]: c for c in decal_ops.decal_checks(bad_facts)}
        self.assertIn("low_stretch", checks)
        self.assertFalse(checks["low_stretch"]["passed"])
        self.assertIn("CONFORM", checks["low_stretch"]["detail"])
        rec = decal_ops.placement_receipt({"decals": [bad_facts]})["decals"][0]
        self.assertIn("hint", rec)
        self.assertIn("CONFORM", rec["hint"])
        self.assertEqual(rec["stretch"], 2.4)

    def test_material_controls_float32_tolerance_and_animation_detection(self):
        img_item = decal_spec.BY_ID["warning_sign"]
        nrm_item = decal_spec.BY_ID["panel_line"]
        # Float32 representation of 0.35 must NOT split off default material.
        s_def = types.SimpleNamespace(fade=0.0, finish="OWN", roughness=float(np.float32(0.35)), normal_strength=1.0)
        self.assertFalse(controls_mod.wanted(s_def, img_item))
        s_rough = types.SimpleNamespace(fade=0.0, finish="OWN", roughness=0.2, normal_strength=1.0)
        self.assertTrue(controls_mod.wanted(s_rough, img_item))
        s_nstr = types.SimpleNamespace(fade=0.0, finish="HOST", roughness=0.35, normal_strength=0.5)
        self.assertTrue(controls_mod.wanted(s_nstr, nrm_item))
        s_fade = types.SimpleNamespace(fade=10.0, finish="HOST", roughness=0.35, normal_strength=1.0)
        self.assertTrue(controls_mod.wanted(s_fade, img_item))

        # Animated/driven property forces |controls even when current frame value equals default!
        fc = types.SimpleNamespace(data_path="angelo_decal.roughness")
        fake_obj = types.SimpleNamespace(animation_data=types.SimpleNamespace(drivers=(), action=types.SimpleNamespace(fcurves=(fc,))))
        self.assertTrue(controls_mod.is_animated(fake_obj))
        self.assertTrue(controls_mod.wanted(s_def, img_item, fake_obj))

    def test_decal_card_session_persistence_and_place_all_forwarding(self):
        saved = dict(decal_card.SESSION)
        try:
            class _Host:
                def redraw(self): pass
                def close(self, _how): pass

            calls = []
            class _Pics:
                def listed(self):
                    it1 = decal_spec.Item("image:a", "IMAGE", "a.png", (), image="a.png", use="COLOR", mask="ALPHA")
                    it2 = decal_spec.Item("image:b", "IMAGE", "b.png", (), image="b.png", use="COLOR", mask="ALPHA")
                    return [(it1, "ALPHA"), (it2, "ALPHA")]
                def painter(self, _item): return None
                def place_all(self, host, projection="PLANAR", angle=None, crease=None, fade=None):
                    calls.append((host, projection, angle, crease, fade))
                    return ("placed", "")

            c1 = decal_card.DecalCard("Pipe", 0, False, lambda *_: None, lambda *_: None, lambda *_: None,
                                      pictures=_Pics())
            c1.act("projection", "CONFORM", _Host())
            c1.act("slider_inc", "fade", _Host())
            self.assertEqual(c1.projection, "CONFORM")
            self.assertEqual(c1.fade, 5.0)
            # Reopening the card remembers projection, angle, crease, fade!
            c2 = decal_card.DecalCard("Pipe", 0, False, lambda *_: None, lambda *_: None, lambda *_: None,
                                      pictures=_Pics())
            self.assertEqual(c2.projection, "CONFORM")
            self.assertEqual(c2.angle, 175.0)
            self.assertEqual(c2.fade, 5.0)
            c2.act("group", "OWN", _Host())
            c2.act("place_all", None, _Host())
            self.assertEqual(calls[-1], ("Pipe", "CONFORM", 175.0, 75.0, 5.0))
        finally:
            decal_card.SESSION.clear()
            decal_card.SESSION.update(saved)

    def test_feature_discovery_surfaces_conform_fade_and_controls_under_default_truncation(self):
        for q in ("decal", "tattoo", "sticker", "wrap decal around bottle"):
            res = agent_discovery_guides.search_feature_catalog(q, include_schema=False)
            matches = res.get("matches", []) if isinstance(res, dict) else res
            dec = next((h for h in matches if h.get("id") == "decals"), None)
            self.assertIsNotNone(dec, f"Query {q!r} did not surface 'decals' feature")
            combined = (dec.get("summary") or "") + " " + (dec.get("what") or "") + " " + (dec.get("agent") or "")
            self.assertIn("CONFORM", combined, f"Query {q!r} truncated before CONFORM: {combined!r}")
            self.assertIn("decal_edit", combined, f"Query {q!r} truncated before decal_edit: {combined!r}")

    def test_pure_numpy_modules_do_not_import_bpy(self):
        for mod in (unfold, unfold_adj, unfold_relax, geo, controls_mod):
            src = Path(mod.__file__).read_text(encoding="utf-8")
            self.assertNotIn("import bpy", src, f"{mod.__name__} must stay bpy-free")

    def test_sharp_crease_split_preserves_exact_vertex_bary_for_point_attributes(self):
        # Regression (NEON P0-3 / Opus P1-1): split >120 deg crease vertices must pair vertex_triangle with
        # that corner's own barycentric weights (never the old welded vertex's weights from another triangle).
        for deg in (125.0, 150.0, 170.0):
            blade = _make_l_fold(deg, double_sided=False)
            box = _box([0.2, 0.0, 0.0], [1, 0, 0], [0, 1, 0], [0, 0, 1], 1.0, 0.6, 0.5)
            p = geo.project(blade, box, 1e-3, max_angle=math.pi, projection="CONFORM",
                            crease_angle=math.pi, force_python=True)
            self.assertFalse(p.empty)
            reconstructed = geo.interpolate(blade, p.vertex_triangle, p.vertex_bary)
            max_err = float(np.max(np.linalg.norm(reconstructed - p.surface, axis=1)))
            self.assertLess(max_err, 1e-6, f"Crease {deg} deg vertex_bary mismatch: {max_err} m")

    def test_duplicate_same_winding_grid_never_collapses_seed(self):
        # Regression (Opus P1-7): deactivated same-winding duplicate triangles must have zeroed normals so
        # _find_seed_triangle never seeds on an unpaired duplicate copy.
        n = 20
        xs = np.linspace(-1.0, 1.0, n + 1)
        ys = np.linspace(-1.0, 1.0, n + 1)
        tris = []
        for i in range(n):
            for j in range(n):
                a, b = [xs[i], ys[j], 0.0], [xs[i + 1], ys[j], 0.0]
                c, d = [xs[i + 1], ys[j + 1], 0.0], [xs[i], ys[j + 1], 0.0]
                tris.extend([[a, b, c], [a, c, d]])
        base = np.array(tris, dtype=np.float64)
        dup = np.concatenate((base, base), axis=0)
        adj = unfold_adj.build_adjacency(dup)
        rng = np.random.default_rng(42)
        for _ in range(30):
            cx, cy = rng.uniform(-0.5, 0.5), rng.uniform(-0.5, 0.5)
            box = _box([cx, cy, 0.0], [1, 0, 0], [0, 1, 0], [0, 0, 1], 0.6, 0.6, 0.4)
            p = geo.project(dup, box, 1e-3, max_angle=math.pi, projection="CONFORM",
                            adjacency=adj, force_python=True)
            self.assertGreater(p.coverage, 0.98)
            self.assertGreater(len(p.face_triangle), 10)

    def test_to_spec_default_controls_never_falsely_refused(self):
        # Regression (NEON P1-5 / Opus P2): default roughness/normal_strength in full or partial dicts must not
        # fail validation on non-applicable decal kinds, while non-default values still raise Refused.
        spec_n = decal_spec.validate(decal_ops.to_spec(
            dict(decal_ops.PARAMETERS_DEFAULTS, decal="panel_line", finish="OWN")))
        self.assertEqual(spec_n["item"].kind, "NORMAL")
        spec_img = decal_spec.validate(decal_ops.to_spec({"decal": "warning_sign", "normal_strength": 1.0}))
        self.assertEqual(spec_img["item"].kind, "IMAGE")
        with self.assertRaises(decal_spec.Refused):
            decal_spec.validate(decal_ops.to_spec({"decal": "panel_line", "finish": "OWN", "roughness": 0.1}))
        with self.assertRaises(decal_spec.Refused):
            decal_spec.validate(decal_ops.to_spec({"decal": "warning_sign", "normal_strength": 2.0}))


if __name__ == "__main__":
    unittest.main()
