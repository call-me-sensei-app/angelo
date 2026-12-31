# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests (NO Blender required) for Angelo v4.0.0 Procedural Rigging, Shot Sculpt & Live Cage Studio."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import action_catalog, engine_link_server  # noqa: E402
from angelo_agent.studios.rig_anim_studio import math_solvers, skin_deform_math, spec  # noqa: E402


class RigAnimStudioMathAndContractTests(unittest.TestCase):
    def test_schema_registration_and_stated_validation_roundtrip(self):
        self.assertIn("rig_anim_studio_ops", action_catalog.ACTION_SCHEMAS)
        # C1 regression: validate_operation MUST only emit stated keys so per-op allow-lists accept every op!
        v_insp = action_catalog.validate_operation({
            "kind": "rig_anim_studio_ops", "target": "doc:scene:00000001", "parameters": {"operation": "INSPECT"},
        })
        self.assertEqual(v_insp["parameters"], {"operation": "INSPECT"})
        v_retime = action_catalog.validate_operation({
            "kind": "rig_anim_studio_ops", "target": "doc:scene:00000001",
            "parameters": {"operation": "SHOT_SCULPT_RETIME", "sculpt_name": "ElbowFix", "frame": 14},
        })
        self.assertEqual(set(v_retime["parameters"]), {"operation", "sculpt_name", "frame"})
        # Disallowed cross-op parameter MUST be rejected during canonical validation!
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "rig_anim_studio_ops", "target": "doc:scene:00000001",
                "parameters": {"operation": "INSPECT", "subdiv_level": 2},
            })
        # Unsafe driver expression MUST be rejected!
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "rig_anim_studio_ops", "target": "doc:scene:00000001",
                "parameters": {
                    "operation": "RIG_REF_LAYER_ADD",
                    "layer_name": "BadDrv",
                    "driver_overrides": [{"bone": "Jaw", "data_path": "rotation_euler", "index": 0, "expression": "__import__('os').system('echo x')"}],
                },
            })
        # Array property driver without index >= 0 MUST be rejected (M4)!
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "rig_anim_studio_ops", "target": "doc:scene:00000001",
                "parameters": {
                    "operation": "RIG_REF_LAYER_ADD",
                    "layer_name": "BadIdx",
                    "driver_overrides": [{"bone": "Jaw", "data_path": "rotation_euler", "index": -1, "expression": "x * 0.5"}],
                },
            })

    def test_modular_rig_hierarchy_quadruped_and_reference_layer_propagation(self):
        bp = {"preset": "HUMANOID_FACE_CURVES", "height_m": 1.80, "modules": math_solvers.default_modules_for_preset("HUMANOID_FACE_CURVES")}
        base = math_solvers.resolve_blueprint_with_layers(bp, [])
        by_name = {b["name"]: b for b in base["bones"]}
        # H12: Neck & Shoulder must parent to top spine bone (Chest for 4-seg spine) with exact tail==head connection!
        self.assertEqual(by_name["Neck"]["parent"], "Chest")
        self.assertAlmostEqual(by_name["Neck"]["head"][2], by_name["Chest"]["tail"][2], places=4)
        # H11: Joint offset on Head MUST propagate to Jaw, Eye.L, and FaceCurve_*!
        jaw_z0 = by_name["Jaw"]["head"][2]
        layers = [
            {
                "name": "Season2", "priority": 20, "enabled": True,
                "joint_offsets": {"Head": [0.0, 0.0, 0.05]},
                "bone_rolls_deg": {"UpperArm.L": 15.0},
                "modules": [{"id": "tail", "kind": "tail_chain", "side": "BOTH", "segments": 3}],
                "driver_overrides": [{"bone": "Jaw", "data_path": "rotation_euler", "index": 0, "expression": "clamp(x * 0.5, -0.3, 0.5)"}],
            },
        ]
        res = math_solvers.resolve_blueprint_with_layers(bp, layers)
        res_map = {b["name"]: b for b in res["bones"]}
        self.assertAlmostEqual(res_map["Jaw"]["head"][2] - jaw_z0, 0.05, places=4)
        self.assertIn("Tail01.L", res_map)
        self.assertIn("Tail01.R", res_map)
        # C2 regression: explicit empty modules=[] must NOT inject humanoid bones on foreign rigs!
        foreign = math_solvers.resolve_blueprint_with_layers({"preset": "CUSTOM_FOREIGN", "modules": []}, [])
        self.assertEqual(foreign["bones"], [])
        # Quadruped preset must generate horizontal spine + front/hind legs, NOT upright human arms!
        quad = math_solvers.resolve_blueprint_with_layers({"preset": "QUADRUPED_MODULAR", "modules": None}, [])
        qnames = {b["name"] for b in quad["bones"]}
        self.assertIn("FrontUpperLeg.L", qnames)
        self.assertIn("HindUpperLeg.R", qnames)
        self.assertNotIn("UpperArm.L", qnames)

    def test_layered_skin_mask_replace_falloff_and_fast_mirror(self):
        verts = [[0.25, 0.0, 1.0], [-0.25, 0.0, 1.0], [0.0, 0.0, 1.5], [0.5, 0.0, 1.0]]
        # H5: unlisted vertices in mask_weights MUST default to 0.0 (not 1.0)!
        layers = [
            {"name": "Base", "priority": 10, "enabled": True, "blend_mode": "REPLACE", "opacity": 1.0,
             "weights": {"Spine": {0: 1.0, 1: 1.0, 2: 1.0, 3: 1.0}}},
            {"name": "ArmMasked", "priority": 20, "enabled": True, "blend_mode": "REPLACE", "opacity": 1.0,
             "mirror_x": True, "mask_weights": {0: 1.0}, "weights": {"UpperArm.L": {0: 0.4, 3: 0.9}}},
        ]
        comp = math_solvers.composite_skin_layers(4, layers, max_influences=4, mesh_verts=verts)
        # Vertex 3 was omitted from mask_weights -> MUST remain 100% Spine!
        self.assertAlmostEqual(comp[3]["Spine"], 1.0, places=4)
        self.assertNotIn("UpperArm.L", comp[3])
        # H6: Vertex 0 had 0.4 soft REPLACE -> preserves 0.6 Spine + 0.4 UpperArm.L!
        self.assertAlmostEqual(comp[0]["UpperArm.L"], 0.4, places=4)
        self.assertAlmostEqual(comp[0]["Spine"], 0.6, places=4)

    def test_rbf_stability_and_pure_python_parity(self):
        # H7: 1 control point with THIN_PLATE must NOT explode to 1000m (constant tail holds exact delta)!
        out1 = math_solvers.solve_rbf_spatial([[1.0, 0.0, 0.0]], [[0.0, 0.0, 0.0]], [[0.01, 0.0, 0.0]], kernel="THIN_PLATE")
        self.assertAlmostEqual(out1[0][0], 0.01, places=3)
        # 4 control points exact interpolation + parity between NumPy and pure-Python fallback (L4)!
        pts = [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        dels = [[0.0, 0.0, 0.0], [0.2, -0.05, 0.15], [0.0, 0.1, 0.0], [0.0, 0.0, 0.08]]
        np_res = math_solvers.solve_rbf_spatial(pts, pts, dels, kernel="THIN_PLATE", radius=0.5)
        saved_np = skin_deform_math._np
        try:
            skin_deform_math._np = None
            py_res = math_solvers.solve_rbf_spatial(pts, pts, dels, kernel="THIN_PLATE", radius=0.5)
        finally:
            skin_deform_math._np = saved_np
        for a, b, exp in zip(np_res, py_res, dels):
            for c in range(3):
                self.assertAlmostEqual(a[c], exp[c], places=3)
                self.assertAlmostEqual(b[c], exp[c], places=3)
        # Voronoi natural-neighbor exact hit + smooth blend.
        vor = math_solvers.solve_voronoi_spatial([[0.0, 0.0, 0.0], [0.5, 0.0, 0.0]], pts[:2], dels[:2])
        self.assertAlmostEqual(vor[0][0], 0.0, places=5)
        self.assertAlmostEqual(vor[1][0], 0.1, places=3)

    def test_agcd_and_agct_binary_codecs_and_handshake_capabilities(self):
        verts = [[0.1, 0.2, 0.3], [-0.4, 0.5, 0.6], [0.0, -0.1, 1.2]]
        # L2: arity-aware CRC differentiates 2 tris vs 1 quad/hex.
        crc_tri = math_solvers.topology_crc32(4, [(0, 1, 2), (0, 2, 3)])
        crc_quad = math_solvers.topology_crc32(4, [(0, 1, 2, 3)])
        self.assertNotEqual(crc_tri, crc_quad)
        # L1: negative frames survive signed round-trip!
        raw = math_solvers.encode_cage_frame(verts, frame=-12, engine="UNREAL", subdiv_level=2, topology_crc=crc_tri)
        dec = math_solvers.decode_cage_frame(raw)
        self.assertEqual(dec["frame"], -12)
        self.assertEqual(dec["engine"], "UNREAL")
        self.assertEqual(dec["subdiv_level"], 2)
        self.assertEqual(dec["topology_crc"], crc_tri)
        self.assertAlmostEqual(dec["verts"][0][0], 10.0, places=3)
        self.assertAlmostEqual(dec["verts"][0][1], -20.0, places=3)
        # AGCT topology handshake payload length check.
        topo = math_solvers.encode_cage_topology(3, [[0, 1, 2]], [[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]], [0], topology_crc=crc_tri)
        self.assertEqual(topo[:4], b"AGCT")
        self.assertEqual(len(topo), 24 + 12 + 4 + 24)
        # C3 regression: LinkServer client_info MUST preserve all 10+ Unreal capabilities including play_sync & cage_stream!
        caps10 = ["durable", "live", "material_sync", "transform_sync", "camera_sync", "bidirectional", "light_sync", "capture", "play_sync", "cage_stream"]
        info = engine_link_server.client_info({"engine": "unreal", "capabilities": caps10})
        self.assertIn("play_sync", info["capabilities"])
        self.assertIn("cage_stream", info["capabilities"])

    def test_shot_envelope_bounds_and_animator_pack_card_1280x720_fit(self):
        # H9: zero ease MUST bound at frame±1 so values never leak across the timeline!
        k0 = math_solvers.build_shot_envelope_keys(10, ease_in=0, ease_out=0, strength=1.0)
        self.assertEqual(k0, [(9, 0.0), (10, 1.0), (11, 0.0)])

        from angelo_agent import animator_pack_card as apc, card_kit as kit
        from test_native_tactile_puppet_pose import VIEW

        class _Src:
            def snapshot(self):
                return apc.Snapshot(
                    armature_name="HeroRig", mesh_name="HeroBody",
                    has_rig_blueprint=True, ref_layer_count=1, skin_layer_count=2,
                    shot_sculpt_count=1, cage_stream_on=True, cache_frame_count=12, sequence_shot_count=2,
                )

            def apply(self, *a, **k):
                return True, "success", "OK", ""

        card = apc.AnimatorPackCard(_Src())
        lo_default = card.layout(VIEW, 1280, 720, 1.0, kit.UiState())
        self.assertLessEqual(lo_default.card[3], 625.0)   # Kit rhythm (4.1.0): groups breathe; inside 720.
        card.select_target_tab("rig_sculpt")
        lo_open = card.layout(VIEW, 1280, 720, 1.0, kit.UiState())
        self.assertLessEqual(lo_open.card[3], 700.0)
        hits = {h[1] for h in lo_open.hits}
        for btn in (
            "rig_blueprint_build", "rig_ref_layer_add", "rig_blueprint_rebuild",
            "shot_sculpt_quick", "sticky_pin_quick", "delta_mush_apply",
            "skin_layers_compile", "zm_cache_build", "zm_cache_clear",
            "cage_stream_toggle", "seq_shot_add", "seq_sync_vse",
        ):
            self.assertIn(btn, hits, f"Button {btn!r} clipped on 1280x720")

    def test_pass2_spec_and_rig_math_regressions(self):
        # Gemini LOW: CAGE_CACHE_EXPORT allows `step` in schema allow-list.
        v_ce = action_catalog.validate_operation({
            "kind": "rig_anim_studio_ops", "target": "doc:scene:00000001",
            "parameters": {"operation": "CAGE_CACHE_EXPORT", "step": 2, "frame_start": 1, "frame_end": 10},
        })
        self.assertEqual(v_ce["parameters"]["step"], 2)

        # Gemini Medium: tail_chain joint_offsets propagate to the curve tip point (len(pts) == len(bones) + 1),
        # delete_bones cleans curve bones/parent, and rename_bones updates curve parent + resolved['renamed_bones'].
        bp = {
            "preset": "CUSTOM",
            "height_m": 1.72,
            "modules": [
                {"id": "spine", "kind": "spine", "segments": 4},
                {"id": "tail", "kind": "tail_chain", "side": "CENTER", "segments": 3},
            ],
        }
        base = math_solvers.resolve_blueprint_with_layers(bp, [])
        base_tail_cv = next(cv for cv in base["curves"] if cv["kind"] == "TAIL")
        self.assertEqual(len(base_tail_cv["points"]), len(base_tail_cv["bones"]) + 1)
        orig_tip_z = base_tail_cv["points"][-1][2]

        shifted = math_solvers.resolve_blueprint_with_layers(bp, [{
            "name": "ShiftAndRename",
            "priority": 10,
            "enabled": True,
            "joint_offsets": {"Tail01": [0.0, 0.0, 0.12]},
            "rename_bones": {"Hips": "PelvisRoot"},
            "delete_bones": ["Tail03"],
        }])
        sh_cv = next(cv for cv in shifted["curves"] if cv["kind"] == "TAIL")
        self.assertAlmostEqual(sh_cv["points"][-1][2] - orig_tip_z, 0.12, places=4)
        self.assertEqual(sh_cv["parent"], "PelvisRoot")
        self.assertNotIn("Tail03", sh_cv["bones"])
        self.assertEqual(shifted["renamed_bones"], {"Hips": "PelvisRoot"})

        # Opus Pass-3 MEDIUM #1: deleting Tail02 in Layer 1 must rebuild curves_by_bone so Layer 2's
        # offset on Tail03 shifts index 1 (Tail03) and index 2 (tip), NOT stale index 2 only!
        orig_t3_z = base_tail_cv["points"][2][2]
        two_ly = math_solvers.resolve_blueprint_with_layers(bp, [
            {"name": "L1_Del", "priority": 10, "enabled": True, "delete_bones": ["Tail02"]},
            {"name": "L2_Off", "priority": 20, "enabled": True, "joint_offsets": {"Tail03": [0.0, 0.0, 0.20]}},
        ])
        two_cv = next(cv for cv in two_ly["curves"] if cv["kind"] == "TAIL")
        self.assertEqual(two_cv["bones"], ["Tail01", "Tail03"])
        self.assertAlmostEqual(two_cv["points"][1][2] - orig_t3_z, 0.20, places=4)
        self.assertAlmostEqual(two_cv["points"][2][2] - orig_tip_z, 0.20, places=4)

        # Opus Pass-3 MEDIUM #2: RIG_REF_LAYER_REMOVE allows allow_overwrite_bones.
        v_rm = action_catalog.validate_operation({
            "kind": "rig_anim_studio_ops", "target": "doc:scene:00000001",
            "parameters": {"operation": "RIG_REF_LAYER_REMOVE", "layer_name": "X", "allow_overwrite_bones": True},
        })
        self.assertTrue(v_rm["parameters"]["allow_overwrite_bones"])


if __name__ == "__main__":
    unittest.main()
