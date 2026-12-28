# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pre-release security, data-loss, ABI, and cross-platform parity regression tests for Angelo v4.0.0."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import gpu_sim_v40_bridge
from angelo_agent.action_catalog import ACTION_SCHEMAS
from angelo_agent.studios.gnm_head.model import load_external_gnm_npz, resolve_gnm_pack_status
from angelo_agent.studios.manifest import V400_STUDIO_EXTENSIONS
from angelo_agent.studios.pbr_paint_v2.engine import composite_dirty_tiles_v2
from angelo_agent.studios.pose_library.store import PoseClipLibrary
from angelo_agent.studios.sim_cache.store import SimCacheStore


class TestV400SecurityAndDataSafety(unittest.TestCase):
    def test_sim_cache_clear_blocks_path_escape_and_unmanaged_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "cache"
            outside = Path(td) / "important_user_data"
            outside.mkdir(parents=True)
            sentinel = outside / "keep.txt"
            sentinel.write_text("precious", encoding="utf-8")

            store = SimCacheStore(root)
            # Traversal and absolute paths MUST raise ValueError
            for bad in ("../important_user_data", "../../tmp", str(outside), "a/b", "..", "."):
                with self.assertRaises(ValueError):
                    store.clear("SMOKE", bad)
            self.assertTrue(sentinel.is_file())

            # Unmanaged folder inside cache root without manifest MUST NOT be deleted
            unmanaged = root / "smoke" / "foreign_dir"
            unmanaged.mkdir(parents=True)
            f_keep = unmanaged / "notes.txt"
            f_keep.write_text("do not delete", encoding="utf-8")
            res = store.clear("SMOKE", "foreign_dir")
            self.assertTrue(f_keep.is_file())
            self.assertEqual(res["removed_dirs"], [])
            self.assertIn(str(unmanaged.resolve()), res["skipped_unmanaged"])

            # Managed folder with manifest IS cleanly deleted
            store.write_manifest("SMOKE", "valid_sim", params={"grid": 16})
            res2 = store.clear("SMOKE", "valid_sim")
            self.assertEqual(len(res2["removed_dirs"]), 1)
            self.assertFalse((root / "smoke" / "valid_sim").exists())
            self.assertTrue(f_keep.is_file())

    def test_sim_cache_relocate_refuses_same_nested_and_foreign_destinations(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "cache"
            store = SimCacheStore(root)
            store.write_manifest("SMOKE", "burn", params={"frames": 4})

            # Same root must fail and preserve cache!
            with self.assertRaises(ValueError):
                store.relocate(root)
            self.assertTrue((root / "smoke" / "burn").is_dir())

            # Nested destination inside current root must fail!
            with self.assertRaises(ValueError):
                store.relocate(root / "nested")
            self.assertTrue((root / "smoke" / "burn").is_dir())

            # Foreign non-empty domain directory must fail!
            foreign = Path(td) / "other"
            (foreign / "smoke").mkdir(parents=True)
            (foreign / "smoke" / "foreign.txt").write_text("keep", encoding="utf-8")
            with self.assertRaises(ValueError):
                store.relocate(foreign)
            self.assertTrue((foreign / "smoke" / "foreign.txt").is_file())
            self.assertTrue((root / "smoke" / "burn").is_dir())

            # Clean destination succeeds with copy-verify-swap
            clean_dst = Path(td) / "moved_cache"
            out = store.relocate(clean_dst)
            self.assertEqual(out["moved_domains"], ["SMOKE"])
            self.assertTrue((clean_dst / "smoke" / "burn").is_dir())
            self.assertFalse((root / "smoke").exists())

    def test_corrupt_pose_library_is_backed_up_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as td:
            lib = PoseClipLibrary(td)
            lib.path.write_text("{corrupt json!!!", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                lib.save_entry("HeroPose", kind="POSE", bones={"Spine": {"loc": [0, 0, 0], "rot_q": [1, 0, 0, 0], "scale": [1, 1, 1]}})
            backups = list(Path(td).glob("*.corrupt.*.json"))
            self.assertTrue(backups, "Expected corrupt pose library backup file")
            self.assertEqual(lib.path.read_text(encoding="utf-8"), "{corrupt json!!!")

    def test_pbr_hiding_all_layers_resets_warm_buffer(self):
        res = 128
        red_layer = [{"name": "Red", "visible": True, "layer_type": "FILL", "blend_mode": "MIX", "opacity": 1.0,
                      "base_color": [1.0, 0.0, 0.0, 1.0], "roughness": 0.1, "metallic": 1.0, "height_offset": 0.8}]
        col, rgh, mtl, hgt, nrm, _ = composite_dirty_tiles_v2(res, red_layer, dirty_tiles=[(0, 0)])
        self.assertGreater(float(col[0, 0, 0]), 0.9)
        bufs = {"res": res, "color": col, "rough": rgh, "metal": mtl, "height": hgt, "normal": nrm}
        hidden = [{**red_layer[0], "visible": False}]
        col2, rgh2, mtl2, hgt2, nrm2, st = composite_dirty_tiles_v2(res, hidden, dirty_tiles=[(0, 0)], buffers=bufs)
        self.assertEqual(st["backend"], "RESET_DEFAULT")
        self.assertAlmostEqual(float(col2[0, 0, 0]), 0.55, places=3)
        self.assertAlmostEqual(float(mtl2[0, 0]), 0.0, places=3)

    def test_manifest_actions_all_match_canonical_action_schemas(self):
        for desc in V400_STUDIO_EXTENSIONS:
            self.assertTrue(desc.actions, f"Studio {desc.id} declares no actions")
            for act in desc.actions:
                self.assertIn(act, ACTION_SCHEMAS, f"Studio {desc.id} action {act!r} missing from ACTION_SCHEMAS")

    def test_gnm_pack_rejects_out_of_range_faces_and_flags_unverified(self):
        with tempfile.TemporaryDirectory() as td:
            bad_npz = Path(td) / "bad_gnm.npz"
            verts = np.zeros((4, 3), dtype=np.float32)
            bad_faces = np.array([[0, 1, 2, 99]], dtype=np.int32)
            np.savez(bad_npz, verts_mean=verts, faces=bad_faces)
            st = resolve_gnm_pack_status(str(bad_npz))
            self.assertTrue(st["installed"])
            self.assertFalse(st["sha256_verified"])
            self.assertEqual(st["tier"], "EXTERNAL_NPZ_UNVERIFIED")
            self.assertIsNone(load_external_gnm_npz(str(bad_npz)))

    def test_gpu_sim_bridge_validates_shapes_and_metal_adjacent_tile_parity(self):
        # Mismatched velocity shape must return None safely instead of reading OOB in C
        bad_ww = gpu_sim_v40_bridge.run_whitewater_native(
            np.zeros((10, 3), dtype=np.float32),
            np.zeros((5, 3), dtype=np.float32),
        )
        self.assertIsNone(bad_ww)
        # Mismatched support map shape must return None safely
        bad_pbr = gpu_sim_v40_bridge.run_pbr_dirty_tiles_native(
            128, [(0, 0)], [{"blend_mode": "MIX", "opacity": 1.0, "base_rgb": (1.0, 0.0, 0.0)}],
            curv_map=np.zeros((64, 64), dtype=np.float32),
        )
        self.assertIsNone(bad_pbr)

        # Explicit METAL vs CPU parity across 4 ADJACENT tiles (tests race-free disjoint normal pass on GPU!)
        res = 256
        tiles = [(0, 0), (1, 0), (0, 1), (1, 1)]
        curv = np.linspace(0.0, 1.0, res * res, dtype=np.float32).reshape((res, res))
        layers = [
            {"blend_mode": "MIX", "mask_source": "NONE", "opacity": 1.0, "base_rgb": (0.3, 0.4, 0.5), "roughness": 0.4, "metallic": 0.2, "height_val": 0.4},
            {"blend_mode": "HEIGHT_BLEND", "mask_source": "CURVATURE", "mask_threshold": 0.35, "mask_contrast": 2.0,
             "opacity": 0.85, "base_rgb": (0.9, 0.6, 0.2), "roughness": 0.2, "metallic": 0.9, "height_val": 0.85, "height_blend_contrast": 0.12},
        ]
        out_cpu = gpu_sim_v40_bridge.run_pbr_dirty_tiles_native(res, tiles, layers, curv_map=curv, backend="CPU")
        if out_cpu is not None and sys.platform == "darwin":
            out_gpu = gpu_sim_v40_bridge.run_pbr_dirty_tiles_native(res, tiles, layers, curv_map=curv, backend="METAL")
            if out_gpu is not None:
                self.assertEqual(out_gpu[5], "METAL")
                self.assertLess(float(np.max(np.abs(out_cpu[0] - out_gpu[0]))), 1e-3)
                self.assertLess(float(np.max(np.abs(out_cpu[4] - out_gpu[4]))), 2e-3)

    def test_cuda_and_hip_have_no_most_vexing_parse_and_vtable_is_versioned(self):
        cuda_src = (ROOT / "intern/angelo_gpu_sim/gpu_sim_cuda.cu").read_text(encoding="utf-8")
        self.assertNotIn("scores(size_t(np))", cuda_src)
        self.assertNotIn("kinds(size_t(np))", cuda_src)
        self.assertIn("scores(static_cast<size_t>(np))", cuda_src)
        self.assertIn("kinds(static_cast<size_t>(np))", cuda_src)
        hdr = (ROOT / "intern/angelo_gpu_sim/gpu_sim_internal.h").read_text(encoding="utf-8")
        self.assertIn("ANGELO_GPUSIM_VTABLE_ABI_VERSION", hdr)
        self.assertIn("uint32_t struct_size;", hdr)
        loader = (ROOT / "intern/angelo_gpu_sim/gpu_sim_plugin_loader.cpp").read_text(encoding="utf-8")
        self.assertIn("angelo_gpu_sim_hip_get_vtable_v2", loader)
        self.assertIn("angelo_gpu_sim_oneapi_get_vtable_v2", loader)
        self.assertIn("LoadLibraryExW", loader)
        oneapi_src = (ROOT / "intern/angelo_gpu_sim/gpu_sim_oneapi.cpp").read_text(encoding="utf-8")
        self.assertIn("oneapi_whitewater", oneapi_src)
        self.assertIn("oneapi_pbr_dirty_tiles", oneapi_src)
        subdiv_src = (ROOT / "source/blender/blenkernel/intern/subdiv_eval.cc").read_text(encoding="utf-8")
        self.assertIn("if (num_verts > 0)", subdiv_src)

    def test_safe_filename_blocks_windows_reserved_and_unicode_collisions(self):
        from angelo_agent.v300_path_guard import safe_filename

        for bad in ("CON", "con", "PRN", "AUX", "NUL", "COM1", "com9", "LPT0", "lpt9"):
            cleaned = safe_filename(bad)
            self.assertNotEqual(cleaned.upper(), bad.upper())
            self.assertTrue(cleaned.startswith("f_"))
        a = safe_filename("壁A_リビング")
        b = safe_filename("壁B_ダイニング")
        self.assertNotEqual(a, b)
        c1 = safe_filename("リビング")
        c2 = safe_filename("ダイニング")
        self.assertNotEqual(c1, c2)

    def test_v400_registry_rules_refs_staged_guard_and_catalog_metadata(self):
        import types
        from angelo_agent import action_v400_registry as v4r
        from angelo_agent.agent_catalog_data import ACTION_ALIASES, ACTION_ROUTING_HINTS
        from angelo_agent.agent_catalog_examples import READ_ONLY_OP_VALUES

        rules = v4r.v400_spec_rules()
        self.assertIn("sim_cache_manage", rules)
        self.assertIn("gnm_head_studio", rules)
        self.assertIn("print_prep_ops", rules)
        self.assertIn("gnm_head_studio", ACTION_ROUTING_HINTS)
        self.assertIn("whitewater", ACTION_ALIASES)
        self.assertIn("pose_library", ACTION_ALIASES)
        self.assertIn("3d_print", ACTION_ALIASES)
        self.assertIn("INSPECT", READ_ONLY_OP_VALUES["sim_cache_manage"][1])
        self.assertIn("PACK_STATUS", READ_ONLY_OP_VALUES["gnm_head_studio"][1])
        self.assertIn("LIST", READ_ONLY_OP_VALUES["pose_library_ops"][1])

        # References extraction covers head_name and cutaway_walls
        refs_head = v4r.v400_references({"kind": "gnm_head_studio", "parameters": {"operation": "UPDATE_IDENTITY", "head_name": "HeroHead"}})
        self.assertIn("HeroHead", refs_head)
        refs_walls = v4r.v400_references({"kind": "arch_interior_suite", "parameters": {"operation": "GI_CUTAWAY", "cutaway_walls": ["Wall_N", "Wall_E"]}})
        self.assertIn("Wall_N", refs_walls)
        self.assertIn("Wall_E", refs_walls)

        # Fail-closed staging detection: live card is NOT staged; staged context IS staged
        live_ctx = types.SimpleNamespace(is_live_card=True, track_id="x", extras={})
        staged_ctx = types.SimpleNamespace(track_id="trk_1", extras={})
        self.assertFalse(v4r.is_staged_context(live_ctx))
        self.assertTrue(v4r.is_staged_context(staged_ctx))

    def test_openxr_max_pooling_and_mirror_bone_boundaries(self):
        from angelo_agent.studios.gnm_head.openxr_bridge import openxr68_to_arkit52
        from angelo_agent.studios.pose_library.store import mirror_bone_name

        ark = openxr68_to_arkit52({
            "LipFunnelerLT": 0.9, "LipFunnelerLB": 0.0, "LipFunnelerRT": 0.0, "LipFunnelerRB": 0.0,
            "InnerBrowRaiserL": 0.8, "InnerBrowRaiserR": 0.0,
        })
        self.assertGreaterEqual(ark["mouthFunnel"], 0.89)
        self.assertGreaterEqual(ark["browInnerUp"], 0.79)
        self.assertEqual(mirror_bone_name("TAIL_01"), "TAIL_01")
        self.assertEqual(mirror_bone_name("UpperArm_L"), "UpperArm_R")
        self.assertEqual(mirror_bone_name("Hand.R"), "Hand.L")
        self.assertEqual(mirror_bone_name("mixamorig:LeftFoot"), "mixamorig:RightFoot")

    def test_ifc4x3_step_unicode_roundtrip(self):
        from angelo_agent.arch_ifc_export import _esc_ifc
        from angelo_agent.arch_ifc_parse import _decode_step_str

        sample = "リビング壁_Café'100% \\ 東"
        enc = _esc_ifc(sample)
        self.assertIn("\\X2\\", enc)
        self.assertEqual(_decode_step_str(enc), sample)

    def test_pbr_cpu_vs_numpy_parity_for_thickness_drip_and_normals(self):
        res = 128
        yy, xx = np.mgrid[0:res, 0:res].astype(np.float32) / float(res - 1)
        curv = np.clip(0.5 + 0.4 * np.sin(xx * 6.28318), 0.0, 1.0).astype(np.float32)
        ao = np.clip(0.3 + 0.6 * yy, 0.0, 1.0).astype(np.float32)
        world_up = np.clip(1.0 - yy, 0.0, 1.0).astype(np.float32)
        thickness = np.clip(xx, 0.0, 1.0).astype(np.float32)
        layers = [
            {"name": "Base", "visible": True, "layer_type": "FILL", "blend_mode": "MIX", "opacity": 1.0,
             "base_color": [0.25, 0.30, 0.35, 1.0], "roughness": 0.5, "metallic": 0.1, "height_offset": 0.4},
            {"name": "Thick", "visible": True, "layer_type": "FILL", "blend_mode": "MIX", "opacity": 0.75,
             "base_color": [0.85, 0.55, 0.25, 1.0], "roughness": 0.3, "metallic": 0.8, "height_offset": 0.8,
             "mask_source": "THICKNESS", "mask_threshold": 0.4, "mask_contrast": 2.0},
            {"name": "Drip", "visible": True, "layer_type": "FILL", "blend_mode": "HEIGHT_BLEND", "opacity": 0.65,
             "base_color": [0.15, 0.22, 0.12, 1.0], "roughness": 0.7, "metallic": 0.0, "height_offset": 0.9,
             "height_blend_contrast": 0.15, "mask_source": "DRIP", "mask_threshold": 0.35, "mask_contrast": 2.0},
        ]
        # Force NumPy path via a non-native procedural layer comparison on pure native stack
        c_nat, r_nat, m_nat, h_nat, n_nat, st_nat = composite_dirty_tiles_v2(
            res, layers, dirty_tiles=[(0, 0), (1, 0), (0, 1), (1, 1)],
            curv=curv, ao=ao, world_up=world_up, thick=thickness,
            backend="CPU",
        )
        # Run NumPy path by temporarily stubbing native bridge to None
        orig = gpu_sim_v40_bridge.run_pbr_dirty_tiles_native
        try:
            gpu_sim_v40_bridge.run_pbr_dirty_tiles_native = lambda *a, **kw: None
            c_np, r_np, m_np, h_np, n_np, st_np = composite_dirty_tiles_v2(
                res, layers, dirty_tiles=[(0, 0), (1, 0), (0, 1), (1, 1)],
                curv=curv, ao=ao, world_up=world_up, thick=thickness,
            )
        finally:
            gpu_sim_v40_bridge.run_pbr_dirty_tiles_native = orig
        self.assertEqual(st_np["backend"], "NUMPY")
        if st_nat["backend"] != "NUMPY":
            self.assertLess(float(np.max(np.abs(c_nat - c_np))), 5e-3)
            self.assertLess(float(np.max(np.abs(h_nat - h_np))), 5e-3)
            self.assertLess(float(np.max(np.abs(n_nat - n_np))), 8e-3)

    def test_v400_ui_cards_state_and_confirm_guards(self):
        import types
        from angelo_agent import animator_pack_card, arch_cad_card, char_studio_card, game_dev_card, pro_scene_card, v30_fluids_card

        class _Host:
            def __init__(self):
                self.redraws = 0
            def redraw(self):
                self.redraws += 1
            def close(self, *_a):
                pass

        # V30FluidsCard requires two-step confirm before clearing cache
        applied = []
        fsrc = types.SimpleNamespace(
            snapshot=lambda: v30_fluids_card.Snapshot(),
            apply=lambda act, preset, host, params=None: (applied.append(act) or (True, "info", "OK", "")),
        )
        fc = v30_fluids_card.V30FluidsCard(fsrc)
        h = _Host()
        fc.act("cache_clear", None, h)
        self.assertEqual(applied, [])
        self.assertTrue(fc.confirm_clear)
        fc.act("cache_clear", None, h)
        self.assertEqual(applied, ["cache_clear"])
        self.assertFalse(fc.confirm_clear)

        # ArchCadCard & GameDevCard version() tracks new v4.0.0 controls
        asrc = types.SimpleNamespace(snapshot=lambda: arch_cad_card.Snapshot())
        ac = arch_cad_card.ArchCadCard(asrc)
        v1 = ac.version()
        ac.floor_pattern = "CHEVRON"
        self.assertNotEqual(v1, ac.version())

        gsrc = types.SimpleNamespace(snapshot=lambda: game_dev_card.Snapshot())
        gc = game_dev_card.GameDevCard(gsrc)
        gv1 = gc.version()
        gc.vat_mode = "RIGID_BODY"
        self.assertNotEqual(gv1, gc.version())

        # AnimatorPackCard, ProSceneCard & CharStudioCard expose audited v4.0.0 actions
        self.assertIn("pose_save", animator_pack_card.AnimatorPackCard.scene_actions)
        self.assertIn("com_hud", animator_pack_card.AnimatorPackCard.scene_actions)
        self.assertIn("secondary_overlap", animator_pack_card.AnimatorPackCard.scene_actions)
        self.assertIn("preserve_uvs", pro_scene_card.ProSceneCard.scene_actions)
        self.assertIn("surface_clear", pro_scene_card.ProSceneCard.scene_actions)
        self.assertIn("gnm_update_head", char_studio_card.CharStudioCard.scene_actions)


if __name__ == "__main__":
    unittest.main()
