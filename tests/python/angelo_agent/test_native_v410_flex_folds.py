# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit & audit-regression tests for Angelo v4.1.0 Entry #9: Dynamic Flex Folds & Stretch Shading."""

import hashlib
import json
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = ROOT / "scripts" / "addons_core"
if str(ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(ADDONS_CORE))
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import suite_isolation  # noqa: E402,F401
import numpy as np  # noqa: E402

from angelo_agent import (  # noqa: E402
    action_signature_card,
    action_v400_registry,
    action_v410_registry,
    agent_catalog_data,
    agent_catalog_data_v410,
    agent_discovery_guides,
    card_kit as kit,
    derived_checks,
    feature_guide_v410,
    garment_studio_card,
    headless_mcp_contract,
    program_spec,
)
from angelo_agent.studios.flex_folds import (  # noqa: E402
    card_section as ff_card,
    emitters as ff_emit,
    math_core as ff_math,
    spec as ff_spec,
)
from test_native_cloth_refit import VIEW  # noqa: E402


class TestFlexFoldsV410(unittest.TestCase):
    def test_no_numpy_spec_and_clean_room_license_hygiene(self):
        ff_dir = ADDONS_CORE / "angelo_agent/studios/flex_folds"
        gpl_files = (
            "__init__.py", "spec.py", "math_core.py", "geonodes.py", "shader_graph.py",
            "gizmos.py", "ops.py", "operators.py", "card_section.py",
        )
        for py_name in gpl_files:
            txt = (ff_dir / py_name).read_text(encoding="utf-8")
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", txt, py_name)
            self.assertNotIn("DocMe", txt, f"{py_name} must be 100% clean-room")
        emit_txt = (ff_dir / "emitters.py").read_text(encoding="utf-8")
        self.assertIn("SPDX-License-Identifier: MIT", emit_txt)
        self.assertNotIn("DocMe", emit_txt, "emitters.py must be 100% clean-room")

        # Verify all 8 fabric presets, styles, strength tiers & per-operation field catalog.
        payload = ff_spec.list_presets_payload()
        self.assertEqual(set(payload["fabric_presets"].keys()), set(ff_spec.FLEX_FABRIC_PRESETS))
        self.assertEqual(set(payload["operation_fields"].keys()), set(ff_spec.FLEX_FOLDS_OPS))
        for preset in ff_spec.FLEX_FABRIC_PRESETS:
            for style in ff_spec.FLEX_STYLE_TIERS:
                for tier in ff_spec.FLEX_STRENGTH_TIERS:
                    cfg = ff_spec.resolve_fabric_config(preset, style=style, strength_tier=tier)
                    self.assertGreaterEqual(cfg["density"], 1.0)
                    self.assertLessEqual(cfg["density"], 24.0)
                    self.assertGreater(cfg["max_spacing_mm"], cfg["min_spacing_mm"])
                    self.assertFalse(cfg["distance_cull_enabled"], "Distance culling must default OFF in Blender")
        stockings = ff_spec.resolve_fabric_config("STOCKINGS")
        self.assertTrue(stockings["enable_sheer_stretch"])
        self.assertGreater(stockings["stretch_transparency"], 1.0)
        self.assertGreater(stockings["denser_folds"], 1.0)
        with self.assertRaises(ValueError):
            ff_spec.resolve_fabric_config("UNKNOWN_FABRIC")

    def test_program_spec_nullable_patch_preservation_and_cross_field_rules(self):
        # P0 regression: validate_program MUST NOT inject fabric_preset='COTTON' on CONFIGURE
        # or overwrite untouched zone fields during UPDATE_ZONE.
        def _val(params):
            return program_spec.validate_program({
                "mode": "PREVIEW",
                "read_set": [{"handle": "doc:object:Tights", "revision": "1"}],
                "write_set": [{"handle": "doc:object:Tights", "revision": "1"}],
                "operations": [{
                    "kind": "flex_folds_ops",
                    "target": "doc:object:Tights",
                    "parameters": params,
                }],
            })

        prog_cfg = _val({"operation": "CONFIGURE", "shadow_blend": "REPLACE"})
        p_cfg = prog_cfg["operations"][0]["parameters"]
        self.assertIsNone(p_cfg["fabric_preset"])
        self.assertIsNone(p_cfg["style"])
        self.assertIsNone(p_cfg["strength_tier"])
        self.assertEqual(p_cfg["shadow_blend"], "REPLACE")

        prog_uz = _val({
            "operation": "UPDATE_ZONE",
            "zone_id": "knee_l",
            "zone": {"along_cm": 18.0},
        })
        z_uz = prog_uz["operations"][0]["parameters"]["zone"]
        self.assertEqual(z_uz["along_cm"], 18.0)
        self.assertIsNone(z_uz["behavior"])
        self.assertIsNone(z_uz["center"])
        self.assertIsNone(z_uz["mirror"])

        # Cross-field validation rules enforced inside validate_program.
        bad_cases = [
            {"operation": "CONFIGURE", "compress_start_pct": 30.0, "compress_full_pct": 20.0},
            {"operation": "CONFIGURE", "min_spacing_mm": 25.0, "max_spacing_mm": 10.0},
            {"operation": "ADD_ZONE", "zone": {"start_deg": 60.0, "full_deg": 40.0}},
            {"operation": "REMOVE_ZONE"},
            {"operation": "STAMP_DRAWN_CREASES", "strokes": []},
            {"operation": "EXPORT_RUNTIME", "runtime_target": "ALL"},
        ]
        for bad_p in bad_cases:
            with self.assertRaises(ValueError, msg=f"Expected cross-field refusal for {bad_p}"):
                _val(bad_p)
        # EXPORT_RUNTIME with dry_run=True is allowed without output_dir and is read-only.
        dry = _val({"operation": "EXPORT_RUNTIME", "runtime_target": "ALL", "dry_run": True})
        self.assertTrue(dry["operations"][0]["parameters"]["dry_run"])
        self.assertTrue(action_v410_registry.is_v410_read_only("flex_folds_ops", {"operation": "EXPORT_RUNTIME", "dry_run": True}))

    def test_wavelength_calibration_and_recessed_valley_height_parity(self):
        for density in (4.0, 9.0, 14.0, 20.0):
            wl_mm = ff_spec.fold_wavelength_mm(density)
            w_rad = ff_spec.fold_angular_freq_rad_per_m(density)
            b_scale = ff_spec.blender_wave_scale_for_wavelength(wl_mm)
            # Blender TexWave evaluates sin(coord * 20 * scale), so period = 2*pi / (20 * scale).
            self.assertAlmostEqual((2.0 * math.pi) / (20.0 * b_scale), wl_mm * 0.001, places=6)
            self.assertAlmostEqual((2.0 * math.pi) / w_rad, wl_mm * 0.001, places=6)

        xs = np.linspace(0.0, 0.2, 32)
        gx, gy = np.meshgrid(xs, xs)
        coords = np.stack([gx.ravel(), gy.ravel()], axis=-1)
        out = ff_math.evaluate_procedural_creases(coords, 1.0, shape="PINCH_POINTS", density=10.0, strength_mm=4.0)
        # Valleys have positive crease_depth and NEGATIVE (recessed) height_mm!
        valley_idx = int(np.argmax(out["crease_depth"]))
        self.assertGreater(float(out["crease_depth"][valley_idx]), 0.5)
        self.assertLess(float(out["height_mm"][valley_idx]), -1.0, "Crease valleys must be recessed (negative height)")

    def test_anisotropic_cauchy_green_strain_tensor_and_principal_axis(self):
        nx, nz = 7, 7
        xs = np.linspace(-0.2, 0.2, nx)
        zs = np.linspace(0.0, 0.4, nz)
        gx, gz = np.meshgrid(xs, zs)
        v0 = np.stack([gx.ravel(), np.zeros(nx * nz), gz.ravel()], axis=-1)
        tris = []
        for j in range(nz - 1):
            for i in range(nx - 1):
                a = j * nx + i
                b, c, d = a + 1, a + nx, a + nx + 1
                tris.extend([(a, b, d), (a, d, c)])
        tris = np.asarray(tris, dtype=np.int32)

        v1 = v0.copy()
        v1[:, 0] *= 1.15
        v1[:, 2] *= 0.75

        strain = ff_math.compute_anisotropic_surface_strain(v0, v1, tris)
        self.assertAlmostEqual(float(np.median(strain["compression_pct"])), 25.0, delta=0.1)
        self.assertAlmostEqual(float(np.median(strain["stretch_pct"])), 15.0, delta=0.1)
        self.assertGreater(float(np.median(np.abs(strain["compression_axis_3d"][:, 2]))), 0.999)

        ca, sa = math.cos(math.radians(45.0)), math.sin(math.radians(45.0))
        rot = np.array([[ca, -sa, 0.0], [sa, ca, 0.0], [0.0, 0.0, 1.0]])
        v_rot = v0 @ rot.T + np.array([1.2, -0.5, 0.3])
        strain_rot = ff_math.compute_anisotropic_surface_strain(v0, v_rot, tris)
        self.assertLess(float(strain_rot["compression_pct"].max()), 1e-6)
        self.assertLess(float(strain_rot["stretch_pct"].max()), 1e-6)

    def test_dual_gating_cm_scale_zones_skin_isolation_and_slot_assignment(self):
        comp = np.array([0.0, 15.0, 35.0])
        stre = np.array([0.0, 20.0, 40.0])
        self.assertAlmostEqual(float(ff_math.evaluate_fold_gate(comp, stre, bend_deg=0.0, behavior="DYNAMIC_CREASES").max()), 0.0, places=6)
        g_bent = ff_math.evaluate_fold_gate(comp, stre, bend_deg=95.0, behavior="DYNAMIC_CREASES")
        self.assertAlmostEqual(float(g_bent[0]), 0.0, places=6)
        self.assertGreater(float(g_bent[2]), 0.95)
        self.assertGreater(float(ff_math.evaluate_fold_gate(comp, stre, bend_deg=95.0, behavior="BEND_ANGLE_ONLY")[0]), 0.95)
        self.assertGreater(float(ff_math.evaluate_fold_gate(comp, stre, bend_deg=0.0, behavior="DYNAMIC_CREASES", fx_value=1.0)[2]), 0.95)

        # Evaluate in cm-scaled local space (scale_xyz = 0.01) + skin_masks isolation!
        pts_cm = np.array([
            [12.0, 2.0, 50.0],    # Left knee (skinned to shin.L)
            [12.0, 2.0, 50.0],    # Overlapping arm vertex at same coord, NOT skinned to shin.L!
            [-12.0, 2.0, 50.0],   # Right knee (mirrored)
            [12.0, -5.0, 50.0],   # Left knee front (stretch)
            [0.0, -10.0, 100.0],  # Waist front
            [0.0, 10.0, 100.0],   # Waist back
        ])
        zones = [
            {"zone_id": "knee_l", "behavior": "DYNAMIC_CREASES", "center": [12.0, 2.0, 50.0], "along_cm": 12.0, "across_cm": 10.0, "wrap": True, "mirror": True, "enabled": True},
            {"zone_id": "knee_stretch", "behavior": "STRETCHED_AREA", "center": [12.0, -5.0, 50.0], "along_cm": 10.0, "across_cm": 10.0, "wrap": False, "mirror": False, "enabled": True},
            {"zone_id": "waist", "behavior": "DYNAMIC_CREASES", "center": [0.0, 0.0, 100.0], "along_cm": 22.0, "across_cm": 12.0, "all_round": True, "mirror": False, "enabled": True},
        ]
        skin_masks = {"knee_l": np.array([1.0, 0.0, 1.0, 0.0, 0.0, 0.0], dtype=np.float32)}
        det = ff_math.evaluate_zones_detailed(
            pts_cm, zones, bend_factor=1.0, lean_dir_xy=(0.0, -1.0),
            scale_xyz=(0.01, 0.01, 0.01), skin_masks=skin_masks,
        )
        self.assertGreater(float(det["fold_mask"][0]), 0.7)
        self.assertAlmostEqual(float(det["fold_mask"][1]), 0.0, places=5, msg="Skin mask must isolate non-limb vertices")
        self.assertAlmostEqual(float(det["fold_mask"][0]), float(det["fold_mask"][2]), delta=1e-4)
        self.assertEqual(int(det["zone_slot"][0]), 0)
        self.assertGreater(float(det["stretch_mask"][3]), 0.7)
        self.assertGreater(float(det["fold_mask"][4]), float(det["fold_mask"][5]))

    def test_shadow_blend_modes_black_fabric_sheer_stretch_and_distance_cull(self):
        xs = np.linspace(0.0, 0.25, 32)
        gx, gy = np.meshgrid(xs, xs)
        coords = np.stack([gx.ravel(), gy.ravel()], axis=-1)

        # 1. Pure black fabric (#000000): DARKEN stays black, REPLACE uses contrasting default slate even without custom_colors!
        dark_on_black = ff_math.evaluate_procedural_creases(
            coords, 1.0, shape="ROLLS", shadow=1.5, shadow_blend="DARKEN", sheen=0.0, base_color=(0.0, 0.0, 0.0),
        )
        rep_default = ff_math.evaluate_procedural_creases(
            coords, 1.0, shape="ROLLS", shadow=1.5, shadow_blend="REPLACE", sheen=0.0, base_color=(0.0, 0.0, 0.0),
        )
        rep_teal = ff_math.evaluate_procedural_creases(
            coords, 1.0, shape="ROLLS", shadow=1.5, shadow_blend="REPLACE", sheen=0.0,
            base_color=(0.0, 0.0, 0.0), custom_colors=True, shadow_color=(0.1, 0.95, 0.75),
        )
        self.assertAlmostEqual(float(dark_on_black["color"].max()), 0.0, places=5)
        self.assertGreater(float(rep_default["color"].max()), 0.25, "Default REPLACE must be legible on pure black")
        self.assertGreater(float(rep_teal["color"][:, 1].max()), 0.75)

        # 2. DARKEN on light fabric actually darkens valleys (was broken 0.18*sh_fac earlier).
        dark_light = ff_math.evaluate_procedural_creases(
            coords, 1.0, shape="ROLLS", shadow=1.5, shadow_blend="DARKEN", sheen=0.0, base_color=(0.8, 0.8, 0.8),
        )
        valley_i = int(np.argmax(dark_light["crease_depth"]))
        self.assertLess(float(dark_light["color"][valley_i, 0]), 0.45)

        # 3. MULTIPLY with magenta tint
        mul_pink = ff_math.evaluate_procedural_creases(
            coords, 1.0, shape="PINCH_POINTS", shadow=1.5, shadow_blend="MULTIPLY", sheen=0.0,
            base_color=(0.85, 0.85, 0.85), custom_colors=True, shadow_color=(0.95, 0.15, 0.65),
        )
        vi = int(np.argmax(mul_pink["crease_depth"]))
        self.assertGreater(float(mul_pink["color"][vi, 0]), float(mul_pink["color"][vi, 1]) + 0.35)

        # 4. Sheer stockings stretch & bunched folds
        sheer_bent = ff_math.evaluate_procedural_creases(
            coords, 0.0, base_alpha=0.72, stretch_gate=1.0, stretch_transparency=1.8, denser_folds=1.4,
        )
        bunched = ff_math.evaluate_procedural_creases(
            coords, 1.0, base_alpha=0.72, stretch_gate=0.0, stretch_transparency=1.8, denser_folds=1.6,
        )
        self.assertLess(float(sheer_bent["alpha"].mean()), 0.35)
        self.assertGreater(float(bunched["alpha"].max()), 0.85)

        # 5. Camera distance culling
        far_eval = ff_math.evaluate_procedural_creases(coords, 1.0, distance_m=9.0, distance_cull_enabled=True, distance_cull_m=8.0)
        self.assertAlmostEqual(float(far_eval["crease_depth"].max()), 0.0, places=6)

    def test_drawn_creases_arc_rotation_and_resting_wrinkle_no_double_hide(self):
        strokes = [
            {"points": [[0.2, 0.5], [0.8, 0.5]], "thickness_mm": 12.0, "strength": 1.0, "stamp_shape": "PINCH", "stamp_rotation_deg": 15.0},
            {"points": [[0.25, 0.3], [0.75, 0.35]], "thickness_mm": 8.0, "strength": 0.85, "stamp_shape": "ARC", "stamp_rotation_deg": -20.0},
        ]
        h_map, n_rgba = ff_math.rasterize_drawn_creases(strokes, picture_size=256)
        self.assertEqual(h_map.shape, (256, 256))
        self.assertGreater(float(h_map.max()), 0.8)
        nxyz = n_rgba[..., :3] * 2.0 - 1.0
        self.assertAlmostEqual(float(np.linalg.norm(nxyz, axis=-1).mean()), 1.0, delta=1e-3)

        # Resting-wrinkle suppression: verify hide_when_straight=0.5 applies 50% (NOT 25% double-squared!).
        img = np.full((128, 128, 4), [0.55, 0.52, 0.50, 1.0], dtype=np.float32)
        yy, xx = np.mgrid[64:96, 64:96]
        img[64:96, 64:96, :3] = np.clip(img[64:96, 64:96, :3] + (0.22 * np.sin((xx + yy) * 0.9))[..., None], 0.0, 1.0)
        orig_std = float(np.std(img[68:92, 68:92, 0]))

        patches = ff_math.detect_resting_wrinkle_spots(img, max_patches=3, grid=4)
        self.assertGreaterEqual(len(patches), 1)
        patched, mask = ff_math.synthesize_resting_wrinkle_suppression(img, patches)
        self.assertLess(float(np.std(patched[68:92, 68:92, 0])), orig_std * 0.25)
        self.assertGreater(float(mask.max()), 0.9)

        # Explicit 0.5 hide_when_straight test: texture stores pure clean swatch RGB + unscaled feathered patch
        # mask in Alpha so shader applies hide_when_straight exactly ONCE (zero double-squaring!).
        flat_img = np.full((64, 64, 4), [0.2, 0.2, 0.2, 1.0], dtype=np.float32)
        flat_img[8:24, 8:24, :3] = 0.8  # clean source swatch
        p_half = [{"target_uv_box": [0.5, 0.5, 0.75, 0.75], "source_uv_box": [0.125, 0.125, 0.375, 0.375], "hide_when_straight": 0.5}]
        out_half, mask_half = ff_math.synthesize_resting_wrinkle_suppression(flat_img, p_half)
        self.assertGreater(float(mask_half[40, 40]), 0.95)
        self.assertAlmostEqual(float(out_half[40, 40, 3]), float(mask_half[40, 40]), delta=1e-4)
        self.assertGreater(float(out_half[40, 40, 0]), 0.75)
        self.assertAlmostEqual(float(mask_half[4, 4]), 0.0, places=5)

    def test_mit_runtime_shader_emitters_all_targets_and_audit_fixes(self):
        cfg_sheer = ff_spec.resolve_fabric_config("STOCKINGS", overrides={"shadow_blend": "REPLACE", "custom_colors": True, "shadow_color": [0.1, 0.9, 0.7]})
        bundle = ff_emit.emit_runtime_bundle("ALL", cfg_sheer, mesh_name="HeroStockings", zones=[{"moving_bone": "shin.L"}])
        self.assertEqual(bundle["license"], "MIT")
        self.assertEqual(set(bundle["targets"]), {"VRCHAT_BUILTIN", "UNITY_URP", "UE5", "GODOT_4", "THREE_TSL", "QUEST_BAKE"})

        expected_files = {
            "AngeloFlexFolds_VRChatBuiltIn.shader",
            "AngeloFlexFoldsVRCEditor.cs",
            "AngeloFlexFolds_URP.shader",
            "AngeloFlexFolds_MF.hlsl",
            "build_angelo_flex_folds_ue5.py",
            "angelo_flex_folds.gdshader",
            "angeloFlexFoldsTSL.js",
            "angelo_flex_folds_quest_manifest.json",
            "angelo_flex_folds_bundle.json",
        }
        self.assertEqual(set(bundle["files"].keys()), expected_files)
        for fname, digest in bundle["sha256"].items():
            self.assertEqual(hashlib.sha256(bundle["files"][fname].encode("utf-8")).hexdigest(), digest)
            self.assertIn("MIT", bundle["files"][fname])

        vrc_shd = bundle["files"]["AngeloFlexFolds_VRChatBuiltIn.shader"]
        self.assertIn("#pragma target 3.0", vrc_shd)
        self.assertIn("_UseVertexStrain", vrc_shd)
        self.assertIn('Range(0,1)) = 0.0', vrc_shd)
        self.assertIn("AngeloSurfGradBump", vrc_shd)
        self.assertIn("Blend SrcAlpha One", vrc_shd)
        self.assertIn('VRCFallback"="Transparent', vrc_shd)

        vrc_cs = bundle["files"]["AngeloFlexFoldsVRCEditor.cs"]
        self.assertIn("#if UNITY_EDITOR", vrc_cs)
        self.assertNotIn(": MonoBehaviour", vrc_cs, "VRChat avatars forbid custom runtime MonoBehaviours")

        urp_shd = bundle["files"]["AngeloFlexFolds_URP.shader"]
        self.assertIn("UniversalPipeline", urp_shd)
        self.assertIn("ShadowCaster", urp_shd)
        self.assertIn("DepthOnly", urp_shd)
        self.assertIn("AngeloSurfGradBump", urp_shd)

        ue5_hlsl = bundle["files"]["AngeloFlexFolds_MF.hlsl"]
        self.assertIn("float3 OutColor", ue5_hlsl)
        self.assertIn("OutNormalWS", ue5_hlsl)
        ue5_py = bundle["files"]["build_angelo_flex_folds_ue5.py"]
        self.assertIn("custom.set_editor_property('code'", ue5_py)
        self.assertIn("additional_outputs", ue5_py)

        three_js = bundle["files"]["angeloFlexFoldsTSL.js"]
        self.assertIn("positionGeometry", three_js)
        self.assertIn("normalNode", three_js)
        self.assertIn("stretchBend", three_js)

        # Opaque Godot shader must NOT write ALPHA (keeps opaque shadows & depth pass).
        cfg_opaque = ff_spec.resolve_fabric_config("DENIM")
        godot_opaque = ff_emit.emit_runtime_bundle("GODOT_4", cfg_opaque)["files"]["angelo_flex_folds.gdshader"]
        self.assertNotIn("ALPHA =", godot_opaque)
        self.assertIn("ALPHA =", bundle["files"]["angelo_flex_folds.gdshader"])

    def test_discovery_signature_card_derived_checks_and_two_state_card_ui(self):
        # Domain, 600-byte compact MCP signature entry, derived_checks, reciprocal routing & synonyms.
        self.assertEqual(action_signature_card.classify_domain("flex_folds_ops"), "Cloth, Garment & Hair")
        sig_entry = headless_mcp_contract.compact_kind_signature_entry("flex_folds_ops")
        encoded = json.dumps(sig_entry, separators=(",", ":"))
        self.assertLessEqual(len(encoded.encode("utf-8")), 600)
        for key in ("operation", "target_object", "armature", "fabric_preset"):
            self.assertIn(key, sig_entry["signature"], f"Compact signature dropped priority param {key!r}")

        self.assertIn("flex_folds_ops", derived_checks.STACK_EDITS)
        self.assertNotIn("flex_folds_ops", derived_checks.BONE_KEEPS)
        self.assertNotIn("flex_folds_ops", derived_checks.NODE_GRAPH_KEEPS)

        self.assertIn("flex_folds_ops", agent_catalog_data.ACTION_ROUTING_HINTS["wrinkle_tension_maps"]["see_also"])
        self.assertIn("pantyhose", agent_discovery_guides._FEATURE_SYNONYMS)
        self.assertNotIn("poiyomi_folds", agent_discovery_guides._FEATURE_SYNONYMS)
        self.assertNotIn("liltoon_folds", agent_discovery_guides._FEATURE_SYNONYMS)
        self.assertIn("flex_folds", {g.id for g in feature_guide_v410.V410_GUIDES})
        self.assertIn("flex_folds_ops", agent_catalog_data_v410.V410_ROUTING_HINTS)

        # 500-line ceiling on Garment Studio card & UI files.
        for fn in ("garment_studio_card.py", "garment_studio_ui.py", "feature_guide_v230.py", "agent_catalog_data.py"):
            n_lines = len((ADDONS_CORE / "angelo_agent" / fn).read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(n_lines, 500, f"{fn} exceeded 500-line ceiling ({n_lines})")

        # Two-state GarmentStudioCard layout & target_tab='flex_folds' test.
        class _Src:
            def __init__(self, snap):
                self._snap = snap
            def snapshot(self):
                return self._snap
            def apply(self, *_a, **_kw):
                return True, "success", "ok", ""

        # State 1: Body-only not installed -> opens flex_folds via select_target_tab, shows Add button, no Remove.
        s1 = garment_studio_card.Snapshot(body_name="AvatarBody", garment_name="", has_flex_folds=False)
        card1 = garment_studio_card.GarmentStudioCard(_Src(s1))
        card1.select_target_tab("flex_folds")
        self.assertTrue(card1.flex_open)
        plan1 = card1.layout(VIEW, 1280, 900, 1.0, kit.UiState())
        acts1 = plan1.hit_actions()
        self.assertIn("flex_quick_setup", acts1)
        self.assertNotIn("flex_remove", acts1)

        # State 2: Installed with preview active -> shows live controls, Reset Pose, Compression toggle, Export, Remove.
        finfo = (4, "STOCKINGS", True, True, "REPLACE", "NATURAL", 2, "AFTER", ("KNEES", "ELBOWS"))
        s2 = garment_studio_card.Snapshot(body_name="AvatarBody", garment_name="Tights", has_flex_folds=True, flex_info=finfo)
        card2 = garment_studio_card.GarmentStudioCard(_Src(s2))
        card2.select_target_tab("flex_folds")
        plan2 = card2.layout(VIEW, 1440, 1400, 1.0, kit.UiState())
        acts2 = plan2.hit_actions()
        for needed in ("flex_place_zone", "flex_sync_gizmos", "flex_preview_bend", "flex_reset_pose",
                       "flex_toggle_compression", "flex_hide_wrinkles", "flex_compare_wrinkles",
                       "flex_export_runtime", "flex_remove", "toggle_flex_tune"):
            self.assertIn(needed, acts2, f"Missing installed Flex Folds card control {needed!r}")
        self.assertNotIn("flex_quick_setup", acts2)
        self.assertTrue(card2.flex_show_compression)


if __name__ == "__main__":
    unittest.main()
