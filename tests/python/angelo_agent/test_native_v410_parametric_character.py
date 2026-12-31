# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit & adversarial regression tests for Angelo v4.1.0 Parametric Character (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import (  # noqa: E402
    anime_card as acard_mod,
    animator_pack_card as apcard_mod,
    card_kit as kit,
    char_studio_card as ccard_mod,
    char_studio_spec as cspec,
    garment_studio_card as gcard_mod,
    ui_text,
)
from angelo_agent.action_catalog import validate_operation, written_references  # noqa: E402
from angelo_agent.agent_catalog_examples import is_read_only_program  # noqa: E402
from angelo_agent.agent_catalog_ux import search_action_catalog  # noqa: E402
from angelo_agent.studios import manifest as studio_manifest  # noqa: E402
from angelo_agent.studios.parametric_character import spec as pspec  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None


class _FakeView:
    _font = _mono = 0

    def measure(self, text, size, font=None):
        return len(str(text)) * size * 0.52

    def wrap(self, value, width, size, font):
        rows, line = [], ""
        for word in str(value).split():
            cand = (line + " " + word).strip()
            if line and self.measure(cand, size) > width:
                rows.append((line, None))
                line = word
            else:
                line = cand
        return rows + [(line, None)]


VIEW = _FakeView()
OBJ_SCENE = "scn:00000000000000000000000000000001:0"
OBJ_BODY = "doc:object:hero_body"
OBJ_SKIRT = "doc:object:idol_skirt"
OBJ_TRIM = "doc:object:chest_bow"
OBJ_HAIR = "doc:object:hero_hair"
OBJ_ARM = "doc:object:hero_rig"


def _make_elliptical_body_cloud(rings, n_u=64):
    """Build Astra's exact 4-ring elliptical test body cloud (verts, tris)."""
    pts = []
    for z, rx, ry in rings:
        for i in range(n_u):
            th = 2.0 * math.pi * i / n_u
            pts.append([rx * math.cos(th), ry * math.sin(th), z])
    tris = []
    for r in range(len(rings) - 1):
        for i in range(n_u):
            i2 = (i + 1) % n_u
            a, b = r * n_u + i, r * n_u + i2
            c, d = (r + 1) * n_u + i2, (r + 1) * n_u + i
            tris.extend(([a, b, c], [a, c, d]))
    return np.asarray(pts, dtype=np.float64), np.asarray(tris, dtype=np.int32)


class ParametricCharacterSpecAndDiscoveryTests(unittest.TestCase):
    def test_no_numpy_bare_imports(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; "
            "from angelo_agent.studios.parametric_character import spec, card_section, catalog_aliases; "
            "assert len(spec.FACE_CURVE_PRESETS) == 5 and len(spec.PUPIL_SHAPES) == 4; "
            "assert len(spec.TIER_PRESETS) == 5 and len(spec.COSTUME_TRIM_KINDS) == 5; "
            "assert 'apply_coupled_recipe' in card_section.CHAR_COUPLED_SCENE_ACTIONS; "
            "assert 'apply_face_curves' in card_section.ANIME_FACE_CURVE_ACTIONS; "
            "assert 'sec_chains_build' in card_section.ANIMATOR_SEC_CHAIN_ACTIONS; "
            "assert '星形の瞳' in catalog_aliases.PARAM_CHAR_ALIASES"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_schemas_ergonomics_and_validation_guards(self):
        op_meas = validate_operation({
            "kind": "char_measure", "target": OBJ_BODY,
            "parameters": {"include_cross_sections": True, "cross_section_rings": 32},
        })
        self.assertTrue(is_read_only_program({"operations": [op_meas]}))

        # Ergonomic hex/RGB-3 colors + lowercase enums across all 4 tracks
        op_eye = validate_operation({
            "kind": "anime_eye_kit", "target": OBJ_BODY,
            "parameters": {
                "face_curve_preset": "idol_star", "pupil_shape": "star",
                "face_curves_mm": [{"role": "blush_arc", "points_mm": [[20.0, -10.0], [38.0, -12.0]], "color": "#ff66aa"}],
            },
        })
        self.assertEqual(op_eye["parameters"]["face_curve_preset"], "IDOL_STAR")
        self.assertEqual(op_eye["parameters"]["pupil_shape"], "STAR")
        self.assertEqual(op_eye["parameters"]["face_curves_mm"][0]["role"], "BLUSH_ARC")
        self.assertEqual(len(op_eye["parameters"]["face_curves_mm"][0]["color"]), 4)

        op_sk = validate_operation({
            "kind": "garment_pattern_create", "target": None,
            "parameters": {
                "alias": "idol_skirt", "body_object": OBJ_BODY, "block": "PLEATED_SKIRT",
                "tier_preset": "idol_4_tier", "tier_colors": ["#ff6600", [0.2, 0.3, 0.8]],
                "ease_mm": 0.0, "pleat_count": 12,
            },
        })
        self.assertEqual(op_sk["parameters"]["tier_preset"], "IDOL_4_TIER")
        self.assertEqual(op_sk["parameters"]["ease_mm"], 0.0)
        self.assertEqual(len(op_sk["parameters"]["tier_colors"][0]), 4)

        op_trim = validate_operation({
            "kind": "garment_procedural_shell", "target": OBJ_SKIRT,
            "parameters": {
                "operation": "COSTUME_TRIM_ADD", "trim_kind": "ribbon_bow", "trim_zone": "chest_center",
                "trim_color": "#ffff00", "alias": "chest_bow",
            },
        })
        self.assertEqual(op_trim["parameters"]["alias"], "chest_bow")
        self.assertAlmostEqual(op_trim["parameters"]["trim_color"][0], 1.0, places=3)

        op_ts = validate_operation({
            "kind": "garment_trim_shade", "target": OBJ_SKIRT,
            "parameters": {"costume_trim": "ribbon_bow", "costume_trim_zone": "back_waist", "costume_trim_color": "#ff2288"},
        })
        self.assertEqual(op_ts["parameters"]["costume_trim"], "RIBBON_BOW")

        op_sec = validate_operation({
            "kind": "rig_anim_studio_ops", "target": OBJ_SCENE,
            "parameters": {
                "operation": "SECONDARY_CHAIN_BUILD", "target_mesh": OBJ_SKIRT, "alias": "skirt_rig",
                "chain_layout": "radial_skirt", "spring_preset": "crisp_pleat", "chain_count": 8,
            },
        })
        self.assertEqual(op_sec["parameters"]["alias"], "skirt_rig")
        self.assertEqual(op_sec["parameters"]["chain_layout"], "RADIAL_SKIRT")

        # Strict refusal guards (P0/P1 audit findings)
        for bad in (
            {"kind": "garment_pattern_create", "target": None, "parameters": {"body_object": OBJ_BODY, "block": "FITTED_TEE", "tier_preset": "IDOL_4_TIER"}},
            {"kind": "garment_procedural_shell", "target": OBJ_SKIRT, "parameters": {"operation": "MULTI_TIER_SKIRT"}},
            {"kind": "garment_procedural_shell", "target": OBJ_SKIRT, "parameters": {"operation": "MULTI_TIER_SKIRT", "body_object": OBJ_BODY, "tier_preset": "NONE"}},
            {"kind": "garment_procedural_shell", "target": OBJ_SKIRT, "parameters": {"operation": "COSTUME_TRIM_ADD", "trim_zone": "CUSTOM_POINT"}},
            {"kind": "char_proportion_sculpt", "target": OBJ_BODY, "parameters": {"shape_key_name": "_Angelo_ParamBase"}},
            {"kind": "char_proportion_sculpt", "target": OBJ_BODY, "parameters": {"write_as_shape_key": True, "cascade_armature": True, "armature": OBJ_ARM}},
            {"kind": "char_proportion_sculpt", "target": OBJ_BODY, "parameters": {"cascade_armature": True}},
            {"kind": "rig_anim_studio_ops", "target": OBJ_SCENE, "parameters": {"operation": "SECONDARY_CHAIN_BUILD"}},
            {"kind": "rig_anim_studio_ops", "target": OBJ_SCENE, "parameters": {"operation": "SECONDARY_CHAIN_REMOVE", "armature": OBJ_ARM}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation(bad)

        # Reference tracking & read-only checks
        op_sculpt = validate_operation({
            "kind": "char_proportion_sculpt", "target": OBJ_BODY,
            "parameters": {
                "armature": OBJ_ARM, "body_fat": 0.45, "cascade_armature": True,
                "cascade_garments": [OBJ_SKIRT], "cascade_trims": [OBJ_TRIM], "cascade_hair": OBJ_HAIR,
            },
        })
        self.assertTrue({OBJ_ARM, OBJ_SKIRT, OBJ_TRIM, OBJ_HAIR} <= set(cspec.char_studio_references(op_sculpt)))
        self.assertTrue({OBJ_BODY, OBJ_SKIRT, OBJ_TRIM, OBJ_HAIR, OBJ_ARM} <= set(written_references(op_sculpt, validated=True)))
        self.assertTrue(is_read_only_program({"operations": [validate_operation({
            "kind": "garment_procedural_shell", "target": OBJ_SKIRT, "parameters": {"operation": "COSTUME_TRIM_INSPECT"},
        })]}))

    def test_catalog_query_examples_cjk_and_manifest_routing(self):
        # Verify flex_folds no longer steals multi-tier skirt / costume trim keywords
        flex_desc = next(d for d in studio_manifest.V400_STUDIO_EXTENSIONS if d.id == "flex_folds")
        for stolen in ("multi tier skirt", "costume trim", "ribbon bow"):
            self.assertNotIn(stolen, flex_desc.keywords)

        # Query-aware executable examples & ranking (Astra P1-20 probes)
        r_bow = search_action_catalog("ribbon bow", limit=3, compact=False)["matches"]
        self.assertEqual(r_bow[0]["kind"], "garment_procedural_shell")
        self.assertEqual(r_bow[0]["minimal_example"]["parameters"]["operation"], "COSTUME_TRIM_ADD")

        r_tier = search_action_catalog("multi tier skirt", limit=3, compact=False)["matches"]
        self.assertEqual(r_tier[0]["kind"], "garment_pattern_create")
        self.assertEqual(r_tier[0]["minimal_example"]["parameters"]["tier_preset"], "IDOL_4_TIER")

        r_star = search_action_catalog("star pupil", limit=3, compact=False)["matches"]
        self.assertEqual(r_star[0]["kind"], "anime_eye_kit")
        self.assertEqual(r_star[0]["minimal_example"]["parameters"]["pupil_shape"], "STAR")

        r_bones = search_action_catalog("skirt bones", limit=3, compact=False)["matches"]
        self.assertEqual(r_bones[0]["kind"], "rig_anim_studio_ops")
        self.assertEqual(r_bones[0]["minimal_example"]["parameters"]["operation"], "SECONDARY_CHAIN_BUILD")

        for q, expected_kind in (("pupil_shape", "anime_eye_kit"), ("星形の瞳", "anime_eye_kit"), ("多层百褶裙", "garment_pattern_create"), ("치마 뼈", "rig_anim_studio_ops")):
            m = search_action_catalog(q, limit=3)["matches"]
            self.assertTrue(m and m[0]["kind"] == expected_kind, (q, [x["kind"] for x in m]))


class ParametricCharacterAdversarialMathTests(unittest.TestCase):
    def setUp(self):
        if np is None:
            self.skipTest(required_skip("numpy"))

    def test_darboux_exact_triangle_scale_precision_and_reflection(self):
        from angelo_agent.studios.parametric_character.anchors import (
            compute_barycentric_anchor_records,
            evaluate_barycentric_anchors,
        )

        # 1. Sub-millimeter (0.5 mm) triangle closest-point accuracy (Astra P1-01)
        hv_sm = np.array([[0.0, 0.0, 0.0], [5e-4, 0.0, 0.0], [0.0, 5e-4, 0.0]], dtype=np.float64)
        ht_sm = np.array([[0, 1, 2]], dtype=np.int32)
        q_sm = np.array([[2e-4, 1.5e-4, 1e-4]], dtype=np.float64)
        rec_sm = compute_barycentric_anchor_records(hv_sm, ht_sm, q_sm)
        err_sm_mm = float(np.max(np.linalg.norm(evaluate_barycentric_anchors(hv_sm, rec_sm) - q_sm, axis=1)) * 1000.0)
        self.assertLess(err_sm_mm, 1e-4)

        # 2. 100 m translation precision (Astra P1-01)
        hv_far = hv_sm * 2000.0 + np.array([100.0, -100.0, 50.0])
        q_far = np.array([[100.25, -99.75, 50.05]])
        rec_far = compute_barycentric_anchor_records(hv_far, ht_sm, q_far)
        err_far_mm = float(np.max(np.linalg.norm(evaluate_barycentric_anchors(hv_far, rec_far) - q_far, axis=1)) * 1000.0)
        self.assertLess(err_far_mm, 0.01)

        # 3. X-reflection handedness preservation (zero +1 mm normal inversion!)
        hv_ref0 = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
        q_ref0 = np.array([[0.25, 0.25, 0.05]], dtype=np.float64)
        rec_ref = compute_barycentric_anchor_records(hv_ref0, ht_sm, q_ref0)
        hv_ref1 = hv_ref0.copy()
        hv_ref1[:, 0] *= -1.0
        ev_ref = evaluate_barycentric_anchors(hv_ref1, rec_ref, host_handedness=-1.0)
        self.assertAlmostEqual(float(ev_ref[0, 2]), 0.05, places=5)

        # 4. Large triangle occluded by 36 small nearby triangles (beats 24-centroid cutoff!)
        verts = [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 2.0, 0.0]]
        tris = [[0, 1, 2]]
        for k in range(36):
            ox, oy = 0.02 + 0.005 * (k % 6), 0.02 + 0.005 * (k // 6)
            base = len(verts)
            verts.extend([[ox, oy, 0.05], [ox + 0.002, oy, 0.05], [ox, oy + 0.002, 0.05]])
            tris.append([base, base + 1, base + 2])
        rec_occ = compute_barycentric_anchor_records(np.array(verts), np.array(tris, dtype=np.int32), np.array([[0.03, 0.03, 0.001]]))
        self.assertEqual(rec_occ["records"][0][:3], [0, 1, 2])

    def test_cross_section_360mm_width_arms_center_and_unavailable_rmse(self):
        from angelo_agent.studios.parametric_character.cross_section_math import (
            expand_body_fat_controls,
            extract_cross_section_table_mm,
            fit_cross_section_table_mm,
        )

        # Exact 360 mm wide elliptical torso (no 281 mm clipping!)
        v_cyl, t_cyl = _make_elliptical_body_cloud([(z, 0.18, 0.12) for z in np.linspace(0.0, 1.70, 17)], n_u=64)
        rows = extract_cross_section_table_mm(v_cyl, n_rings=10, tris=t_cyl)
        torso_w = [r["width_mm"] for r in rows if r["zone"] == "TORSO"]
        self.assertTrue(torso_w and all(abs(w - 360.0) < 3.0 for w in torso_w), torso_w)

        # Unavailable zone -> rows_used == 0 and rmse_mm is None (never fake 0.0!)
        _out, st_empty = fit_cross_section_table_mm(v_cyl, [{"z_ratio": 0.65, "width_mm": 80.0, "depth_mm": 80.0, "zone": "ARM_L"}])
        self.assertEqual(st_empty["rows_used"], 0)
        self.assertIsNone(st_empty["cross_section_rmse_mm"])

        # center_x_mm / center_y_mm & symmetry_x=False honored!
        shifted_rows = [{"z_ratio": 0.60, "width_mm": 360.0, "depth_mm": 240.0, "center_x_mm": 25.0, "center_y_mm": -15.0, "zone": "TORSO"}]
        fit_asym, st_asym = fit_cross_section_table_mm(v_cyl, shifted_rows, symmetry_x=False)
        mid_mask = (v_cyl[:, 2] >= 0.95) & (v_cyl[:, 2] <= 1.10)
        self.assertGreater(float(np.mean(fit_asym[mid_mask, 0])) * 1000.0, 10.0)
        self.assertLess(float(np.mean(fit_asym[mid_mask, 1])) * 1000.0, -5.0)
        self.assertEqual(st_asym["rows_used"], 1)

        # Per-control schema bounds respected in expand_body_fat_controls
        fat_hi = expand_body_fat_controls({"body_fat": 1.0, "torso_depth_scale": 1.4, "neck_thickness_scale": 1.4})
        self.assertLessEqual(fat_hi["torso_depth_scale"], 1.45)
        self.assertLessEqual(fat_hi["neck_thickness_scale"], 1.45)

        # Real humanoid cloud emits ARM_L / ARM_R rows
        from test_native_cloth_refit import _make_synthetic_humanoid_cloud
        hv, _bones = _make_synthetic_humanoid_cloud()
        h_rows = extract_cross_section_table_mm(hv, n_rings=24)
        zones = {r["zone"] for r in h_rows}
        self.assertIn("TORSO", zones)
        self.assertTrue("ARM_L" in zones or "ARM_R" in zones, zones)

    def test_multitier_3d_clearance_uv_seam_and_watertight_trims(self):
        from angelo_agent.studios.parametric_character.costume_trims import generate_trim_local_mesh
        from angelo_agent.studios.parametric_character.multitier_skirt import generate_multitier_skirt_geometry

        # Astra's exact 4-ring elliptical counterexample body
        body_v, _bt = _make_elliptical_body_cloud([
            (0.0, 0.090, 0.070), (0.9095, 0.180, 0.130), (1.0625, 0.130, 0.095), (1.7000, 0.080, 0.080),
        ], n_u=64)
        for kwargs in (
            {"tier_preset": "IDOL_4_TIER", "pleat_count": 4, "tier_radial_gap_mm": 3.0},
            {"tier_preset": "NONE", "tier_count": 5, "pleat_style": "KNIFE", "pleat_count": 5, "tier_radial_gap_mm": 3.0},
            {"tier_preset": "GOTHIC_3_TIER", "pleat_count": 8, "tier_radial_gap_mm": 6.0},
        ):
            g = generate_multitier_skirt_geometry(body_v, **kwargs)
            self.assertEqual(g["inter_tier_intersections"], 0, kwargs)
            self.assertGreater(g["min_inter_tier_gap_mm"], 0.0, kwargs)
            self.assertTrue(all(len(f) == 4 for f in g["faces"]))
            # Verify NO backwards stretched closing UV quad (max u-ratio << 588x!)
            verts = g["verts"]
            for f, uvs in zip(g["faces"], g["face_uvs"]):
                du = uvs[1][0] - uvs[0][0]
                self.assertGreater(du, 0.0, f"Backwards UV quad found: {uvs}")
                geom_e = float(np.linalg.norm(verts[f[1]] - verts[f[0]]))
                if geom_e > 1e-4:
                    self.assertLess(du / geom_e, 2.5, f"Stretched UV seam ratio {du / geom_e:.2f}x")

        # Watertight 2-manifold check (0 boundary edges!) on ALL 5 costume trim kinds
        for kind in pspec.COSTUME_TRIM_KINDS:
            md = generate_trim_local_mesh(kind, scale_m=0.06, count=3)
            self.assertTrue(all(len(f) == 4 for f in md["faces"]), kind)
            edge_cnt = {}
            for f in md["faces"]:
                for i in range(4):
                    e = tuple(sorted((f[i], f[(i + 1) % 4])))
                    edge_cnt[e] = edge_cnt.get(e, 0) + 1
            boundary = sum(1 for c in edge_cnt.values() if c == 1)
            self.assertEqual(boundary, 0, f"{kind} has {boundary} non-manifold boundary edges!")

    def test_secondary_chains_layout_namespacing_and_vrm1_schema(self):
        from angelo_agent.studios.parametric_character.secondary_chains_math import (
            compute_secondary_chain_weights,
            plan_secondary_chains,
        )

        # Ribbon_Tails -> RIBBON_TAILS (NOT HAIR_PONYTAIL!)
        v_rib = np.array([[x, 0.0, z] for z in np.linspace(0.6, 1.1, 8) for x in (-0.06, 0.06)], dtype=np.float64)
        lay, ch_a = plan_secondary_chains(v_rib, layout="AUTO", obj_name="Ribbon_Tails")
        self.assertEqual(lay, "RIBBON_TAILS")
        _lay2, ch_b = plan_secondary_chains(v_rib, layout="AUTO", obj_name="Other_Ribbon_Tails")
        bones_a = {b for c in ch_a for b in c["bones"]}
        bones_b = {b for c in ch_b for b in c["bones"]}
        self.assertTrue(bones_a.isdisjoint(bones_b), (bones_a, bones_b))

        wmap, stats = compute_secondary_chain_weights(v_rib, ch_a, "Spine", max_influences=4)
        self.assertLessEqual(stats["max_influences"], 4)
        self.assertTrue(stats["normalized_ok"])

        desc = pspec.build_spring_export_descriptors(
            "HeroRig", lay, ch_a,
            [{"bone": "Thigh.L", "group": "THIGH_L", "radius_m": 0.065, "offset_vrm1": [0.0, 0.0, 0.0], "tail_vrm1": [0.0, -0.35, 0.0]}],
        )
        vrm = desc["vrm_1_0"]["VRMC_springBone"]
        self.assertEqual(vrm["specVersion"], "1.0")
        self.assertEqual(len(vrm["colliders"]), 1)
        self.assertIn("capsule", vrm["colliders"][0]["shape"])
        self.assertEqual(vrm["colliderGroups"][0]["colliders"], [0])
        self.assertEqual(vrm["springs"][0]["colliderGroups"], [0])
        self.assertEqual(len(desc["godot_spring_bone"]["colliders"]), 1)
        self.assertEqual(len(desc["unreal_kawaii_physics"]["capsule_limits"]), 1)


class ParametricCharacterAllFourCardsTests(unittest.TestCase):
    def tearDown(self):
        for mod in (ccard_mod, gcard_mod, apcard_mod):
            mod.SESSION["collapsed"] = None
            mod.SESSION["anchor"] = None
        acard_mod.SESSION["anchor"] = None

    def test_char_studio_card_non_destructive_and_hydration(self):
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        calls = []
        state = {"snap": ccard_mod.Snapshot(
            object_name="HeroA", armature_name="HeroRig", tri_count=8200, measured_height_cm=166.0,
            coupled_recipe=(True, 0.35, 1.15, 1.20, 0.10, False),
        )}
        c_src = SimpleNamespace(
            snapshot=lambda: state["snap"],
            apply=lambda a, h, params=None: (calls.append((a, dict(params or {}))) or (True, "info", "OK", "")),
        )
        c_card = ccard_mod.CharStudioCard(c_src)
        for rtl in (False, True):
            with self.subTest(card="char", rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                self.assertLessEqual(c_card.layout(VIEW, 1280, 800, 1.0, kit.UiState()).card[3], 535.0)
        # Recipe hydration on object sync
        self.assertAlmostEqual(c_card.body_fat, 0.35, places=3)
        self.assertFalse(c_card.cascade_armature)
        # Plain Apply Proportions MUST NOT inject cascade_armature=True or save_recipe=True!
        c_card.act("apply_proportions", None, host)
        self.assertNotIn("cascade_armature", calls[-1][1])
        self.assertNotIn("save_recipe", calls[-1][1])
        # Coupled & Reset Coupled pass explicit params and reset sliders cleanly
        c_card.act("toggle_prop", None, host)
        plan_p = c_card.layout(VIEW, 1280, 1200, 1.0, kit.UiState())
        self.assertTrue({"apply_coupled_recipe", "reset_coupled_recipe", "toggle_cascade_armature"} <= plan_p.hit_actions())
        c_card.act("apply_coupled_recipe", None, host)
        self.assertEqual(calls[-1][0], "apply_coupled_recipe")
        self.assertFalse(calls[-1][1]["cascade_armature"])
        c_card.act("reset_coupled_recipe", None, host)
        self.assertEqual(calls[-1][1]["body_fat"], 0.0)
        self.assertEqual(c_card.body_fat, 0.0)

    def test_garment_anime_and_animator_cards(self):
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        # Garment Studio: trims enabled with body-only + reveal_control opens exact disclosures
        g_calls = []
        g_src = SimpleNamespace(
            snapshot=lambda: gcard_mod.Snapshot(body_name="HeroBody", garment_name="", tri_count=0),
            apply=lambda a, opts, h: (g_calls.append((a, dict(opts))) or (True, "success", "OK", "")),
        )
        g_card = gcard_mod.GarmentStudioCard(g_src)
        self.assertLessEqual(g_card.layout(VIEW, 1280, 800, 1.0, kit.UiState()).card[3], 625.0)
        self.assertTrue(g_card.reveal_control("multitier_skirt_build"))
        self.assertTrue(g_card.patterns_open)
        self.assertTrue(g_card.reveal_control("costume_trim_add"))
        self.assertTrue(g_card.trim_open)
        plan_gt = g_card.layout(VIEW, 1280, 1600, 1.0, kit.UiState())
        self.assertIn("costume_trim_add", plan_gt.hit_actions())

        # Anime Card: Track 2 Face Curves & Pupils tab (0 px default height growth!)
        a_calls = []
        a_src = SimpleNamespace(
            snapshot=lambda: acard_mod.Snapshot(names=("HeroHead",)),
            apply=lambda a, opts, h: (a_calls.append((a, dict(opts))) or (True, "OK")),
        )
        a_card = acard_mod.AnimeCard(a_src)
        a_card.select_target_tab("FACE_CURVES")
        self.assertEqual(a_card.active_tab, "FACE_CURVES")
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan_a = a_card.layout(VIEW, 1280, 900, 1.0, kit.UiState())
                self.assertIn("apply_face_curves", plan_a.hit_actions())
        a_card.act("pupil_shape", "HEART", host)
        a_card.act("apply_face_curves", None, host)
        self.assertEqual(a_calls[-1], ("apply_face_curves", {"face_curve_preset": "IDOL_STAR", "pupil_shape": "HEART", "eye_scale": 1.0}))

        # Animator Pack: Track 4 Secondary Spring Chains inside RIG_SCULPT
        ap_calls = []
        ap_src = SimpleNamespace(
            snapshot=lambda: apcard_mod.Snapshot(armature_name="HeroRig", mesh_name="IdolSkirt"),
            apply=lambda a, v, opts, h: (ap_calls.append((a, dict(opts))) or (True, "success", "OK", "")),
        )
        ap_card = apcard_mod.AnimatorPackCard(ap_src)
        ap_card.select_target_tab("SECONDARY_CHAINS")
        self.assertTrue(ap_card.pose_lib_open and ap_card.pose_lib_tab == "RIG_SCULPT" and ap_card.sec_chains_open)
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan_ap = ap_card.layout(VIEW, 1400, 1200, 1.0, kit.UiState())
                self.assertTrue({"sec_chains_build", "sec_chains_remove"} <= plan_ap.hit_actions())
        ap_card.act("sec_chain_layout", "COAT_TAIL", host)
        ap_card.act("sec_chains_build", None, host)
        self.assertEqual(ap_calls[-1][0], "sec_chains_build")
        self.assertEqual(ap_calls[-1][1]["sec_chain_layout"], "COAT_TAIL")


if __name__ == "__main__":
    unittest.main()
