# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit, PSD codec, math symmetry, security, discovery & AnimeCard UX tests for v4.0.0 puppet_25d."""

import suite_isolation  # noqa: F401

import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card,
    action_v400_registry as v4r,
    agent_catalog_ux,
    agent_discovery_guides,
    anime_card,
    card_kit as kit,
    external_mcp_tools,
    feature_guide,
    routing,
    shelves_migrator_spec as sms,
    studio_command_palette as pal,
    v330_tools_registry,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.studios.puppet_25d.decompose import (  # noqa: E402
    decompose_portrait_rgba,
    synthesize_anime_preset_layers,
)
from angelo_agent.studios.puppet_25d.layers_math import (  # noqa: E402
    build_curved_card_mesh_data,
    compute_puppet_shape_keys,
    dilate_rgb_into_transparent,
    infer_layer_role,
    simulate_hair_spring_track,
)
from angelo_agent.studios.puppet_25d.psd_codec import (  # noqa: E402
    packbits_decode,
    packbits_encode,
    read_psd,
    write_psd,
)
from angelo_agent.studios.puppet_25d.view_cheat_math import (  # noqa: E402
    VIEW_CHEAT_KEYS,
    blender_simple_driver_exprs,
    camera_angle_cheat_weights,
    compute_3d_view_cheat_deltas,
    detect_head_facial_frame,
    generate_engine_view_cheat_scripts,
)
from test_native_w3_ui_cards import FakeAnimeSource, FakeHost, FakeView, _hits, _patch_locale  # noqa: E402


class PsdCodecTests(unittest.TestCase):
    def test_packbits_roundtrip_literals_runs_and_mixed(self):
        samples = [
            b"",
            b"\x42",
            b"\x7f" * 200,
            bytes(range(256)),
            b"\x01\x02\x03" + b"\xaa" * 50 + b"\x10\x11\x12\x13" + b"\x00" * 130,
        ]
        for raw in samples:
            enc = packbits_encode(raw)
            dec = packbits_decode(enc, len(raw))
            self.assertEqual(dec, raw)

    def test_layered_psd_unicode_luni_and_pixel_exact_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "hero_unicode.psd"
            w, h = 64, 48
            bg = np.zeros((h, w, 4), dtype=np.uint8)
            bg[4:40, 8:56] = [40, 140, 190, 255]
            face = np.zeros((h, w, 4), dtype=np.uint8)
            face[10:34, 18:46] = [250, 220, 205, 255]
            bangs = np.zeros((h, w, 4), dtype=np.uint8)
            bangs[6:20, 16:48] = [70, 175, 200, 220]
            iris = np.zeros((h, w, 4), dtype=np.uint8)
            iris[16:24, 24:32] = [30, 80, 210, 255]

            layers = [
                {"name": "後ろ髪", "rgba_u8": bg, "opacity": 1.0, "visible": True},
                {"name": "head_base_日本語", "rgba_u8": face, "opacity": 0.9, "visible": True},
                {"name": "前髪", "rgba_u8": bangs, "opacity": 1.0, "visible": False},
                {"name": "左目_虹彩", "rgba_u8": iris, "opacity": 1.0, "visible": True},
            ]
            info = write_psd(p, w, h, layers, overwrite=False)
            self.assertEqual(info["layer_count"], 4)
            self.assertEqual(info["layer_names"], ["後ろ髪", "head_base_日本語", "前髪", "左目_虹彩"])
            self.assertTrue(p.is_file())
            self.assertEqual(p.read_bytes()[:4], b"8BPS")

            with self.assertRaises(FileExistsError):
                write_psd(p, w, h, layers, overwrite=False)

            parsed = read_psd(p)
            self.assertEqual((parsed["width"], parsed["height"]), (w, h))
            self.assertEqual(len(parsed["layers"]), 4)
            for orig, got in zip(layers, parsed["layers"]):
                self.assertEqual(got["name"], orig["name"])
                self.assertEqual(got["visible"], orig["visible"])
                self.assertAlmostEqual(got["opacity"], orig["opacity"], delta=0.01)
                np.testing.assert_array_equal(got["rgba_u8"], orig["rgba_u8"])

    def test_psd_raster_layer_mask_oom_bomb_truncation_and_flattened_alpha(self):
        with tempfile.TemporaryDirectory() as td:
            # 1. Layer mask (ch_id == -2) cleanly masks layer alpha
            w, h = 16, 16
            header = struct.pack(">4sH6sHIIHH", b"8BPS", 1, b"\x00" * 6, 4, h, w, 8, 3)
            # One full-canvas opaque red layer with an 8x16 left-half white / default-black mask!
            raw_r = struct.pack(">H", 0) + bytes([220] * (h * w))
            raw_g = struct.pack(">H", 0) + bytes([40] * (h * w))
            raw_b = struct.pack(">H", 0) + bytes([40] * (h * w))
            raw_a = struct.pack(">H", 0) + bytes([255] * (h * w))
            raw_m = struct.pack(">H", 0) + bytes([255] * (h * 8))  # bbox (0, 0, 16, 8)
            ch_info = b"".join(
                struct.pack(">hI", cid, len(pl))
                for cid, pl in ((-2, raw_m), (-1, raw_a), (0, raw_r), (1, raw_g), (2, raw_b))
            )
            mask_data = struct.pack(">iiiiBBH", 0, 0, h, 8, 0, 0, 0)
            pascal = b"\x04Mask\x00\x00\x00"
            extra = struct.pack(">I", len(mask_data)) + mask_data + struct.pack(">I", 0) + pascal
            lrec = (
                struct.pack(">iiiiH", 0, 0, h, w, 5)
                + ch_info
                + struct.pack(">4s4sBBBB", b"8BIM", b"norm", 255, 0, 0, 0)
                + struct.pack(">I", len(extra))
                + extra
            )
            li_body = struct.pack(">h", -1) + lrec + raw_m + raw_a + raw_r + raw_g + raw_b
            if len(li_body) % 2:
                li_body += b"\x00"
            li = struct.pack(">I", len(li_body)) + li_body
            lm = struct.pack(">I", len(li) + 4) + li + struct.pack(">I", 0)
            masked_p = Path(td) / "masked.psd"
            masked_p.write_bytes(header + struct.pack(">II", 0, 0) + lm)
            got = read_psd(masked_p)["layers"][0]["rgba_u8"]
            self.assertEqual(int(got[4, 2, 3]), 255)   # Inside mask
            self.assertEqual(int(got[4, 12, 3]), 0)    # Outside mask (default=0)

            # 2. OOM cumulative pixel bomb (4096x4096 x 20 layers = 335M px > 67M cap) refuses immediately!
            bomb_hdr = struct.pack(">4sH6sHIIHH", b"8BPS", 1, b"\x00" * 6, 4, 4096, 4096, 8, 3)
            bomb_li = struct.pack(">Ih", 2, -20)
            bomb_lm = struct.pack(">I", len(bomb_li) + 4) + bomb_li + struct.pack(">I", 0)
            bomb_p = Path(td) / "bomb.psd"
            bomb_p.write_bytes(bomb_hdr + struct.pack(">II", 0, 0) + bomb_lm)
            with self.assertRaises(ValueError):
                read_psd(bomb_p)

            # 3. Truncated PSD fuzzing across entire header + Layer/Mask section: EVERY cut raises ValueError (never struct.error!)
            valid_p = Path(td) / "valid.psd"
            write_psd(valid_p, 16, 16, [{"name": "L0", "rgba_u8": np.full((16, 16, 4), 200, dtype=np.uint8)}])
            raw_valid = valid_p.read_bytes()
            lm_len = struct.unpack(">I", raw_valid[34:38])[0]
            lm_end = 38 + lm_len
            trunc_p = Path(td) / "trunc.psd"
            for cut in list(range(26, lm_end, 3)) + [lm_end - 1]:
                trunc_p.write_bytes(raw_valid[:cut])
                with self.assertRaises(ValueError, msg=f"Truncation at {cut} must raise ValueError"):
                    read_psd(trunc_p)

            # 4. Flattened PSD with 4 channels and raw_count == 0 (no transparency flag) keeps opaque alpha=255
            flat_hdr = struct.pack(">4sH6sHIIHH", b"8BPS", 1, b"\x00" * 6, 4, 4, 4, 8, 3)
            # 4th channel is a spot/selection channel of all 0s -> must NOT make image invisible!
            img_data = struct.pack(">H", 0) + bytes([100] * 16) + bytes([120] * 16) + bytes([140] * 16) + bytes([0] * 16)
            flat_p = Path(td) / "flattened_spot.psd"
            flat_p.write_bytes(flat_hdr + struct.pack(">III", 0, 0, 0) + img_data)
            flat_rgba = read_psd(flat_p)["layers"][0]["rgba_u8"]
            self.assertEqual(int(flat_rgba[0, 0, 3]), 255)
            self.assertEqual(int(flat_rgba[0, 0, 0]), 100)

    def test_psd_security_guards_block_symlinks_and_corrupt_files(self):
        with tempfile.TemporaryDirectory() as td:
            real_p = Path(td) / "real.psd"
            sym_p = Path(td) / "link.psd"
            arr = np.full((16, 16, 4), 255, dtype=np.uint8)
            write_psd(real_p, 16, 16, [{"name": "L0", "rgba_u8": arr}])
            os.symlink(real_p, sym_p)
            with self.assertRaises(ValueError):
                read_psd(sym_p)
            with self.assertRaises(ValueError):
                write_psd(sym_p, 16, 16, [{"name": "L0", "rgba_u8": arr}], overwrite=True)

            bad_p = Path(td) / "corrupt.psd"
            bad_p.write_bytes(b"NOT_A_PSD" + b"\x00" * 32)
            with self.assertRaises(ValueError):
                read_psd(bad_p)


class Puppet25DMathTests(unittest.TestCase):
    def test_preset_synthesis_and_hybrid_head_only(self):
        full = synthesize_anime_preset_layers("ANIME_PORTRAIT", resolution=128)
        names = [l["name"] for l in full["layers"]]
        for req in ("back_hair", "body", "head_base", "eye_sclera_L", "eye_iris_L", "bangs"):
            self.assertIn(req, names)
        iris_l = next(l for l in full["layers"] if l["name"] == "eye_iris_L")
        self.assertEqual(iris_l["clip_to"], "eye_sclera_L")

        head_only = synthesize_anime_preset_layers("HYBRID_HEAD_ONLY", resolution=128)
        self.assertNotIn("body", [l["name"] for l in head_only["layers"]])

    def test_decompose_flood_fill_preserves_interior_white_and_emits_sclera(self):
        # Composite portrait over PURE WHITE background — border flood-fill MUST preserve interior white sclera!
        syn = synthesize_anime_preset_layers("ANIME_PORTRAIT", resolution=128)
        bg = np.full((128, 128, 4), [255, 255, 255, 255], dtype=np.float32)
        for lyr in syn["layers"]:
            a = lyr["rgba_u8"][..., 3:4].astype(np.float32) / 255.0
            bg[..., :3] = lyr["rgba_u8"][..., :3].astype(np.float32) * a + bg[..., :3] * (1.0 - a)
        u8 = np.clip(np.round(bg), 0, 255).astype(np.uint8)

        dec = decompose_portrait_rgba(u8, head_only=False)
        roles = [l["role"] for l in dec["layers"]]
        self.assertIn("head_base", roles)
        self.assertIn("bangs", roles)
        self.assertIn("eye_sclera_L", roles)
        self.assertIn("eye_sclera_R", roles)
        self.assertIn("confidence", dec)
        self.assertTrue(dec.get("warnings"))
        hd = next(l for l in dec["layers"] if l["role"] == "head_base")["rgba_u8"]
        self.assertGreater(int((hd[..., 3] > 200).sum()), 200)
        self.assertEqual(int(hd[0, 0, 3]), 0)

    def test_curved_card_ffd_signs_eye_lid_blink_and_adaptive_spring(self):
        syn = synthesize_anime_preset_layers("ANIME_PORTRAIT", resolution=128)
        back = next(l for l in syn["layers"] if l["role"] == "back_hair")
        bangs = next(l for l in syn["layers"] if l["role"] == "bangs")
        iris = next(l for l in syn["layers"] if l["role"] == "eye_iris_L")
        lid = next(l for l in syn["layers"] if l["role"] == "eye_lid_L")
        sclera = next(l for l in syn["layers"] if l["role"] == "eye_sclera_L")

        geo_back = build_curved_card_mesh_data(back["rgba_u8"], 128, 128, height_m=1.6, z_offset_m=-0.012, grid_subdiv=8)
        geo_bangs = build_curved_card_mesh_data(bangs["rgba_u8"], 128, 128, height_m=1.6, z_offset_m=0.018, grid_subdiv=8)
        geo_iris = build_curved_card_mesh_data(iris["rgba_u8"], 128, 128, height_m=1.6, z_offset_m=0.005, grid_subdiv=6)
        geo_lid = build_curved_card_mesh_data(lid["rgba_u8"], 128, 128, height_m=1.6, z_offset_m=0.008, grid_subdiv=6)
        geo_scl = build_curved_card_mesh_data(sclera["rgba_u8"], 128, 128, height_m=1.6, z_offset_m=0.003, grid_subdiv=6)
        self.assertIn("uv_bounds", geo_scl)
        self.assertIn("world_xz_bounds", geo_scl)
        self.assertLess(float(geo_bangs["verts"][:, 1].mean()), float(geo_back["verts"][:, 1].mean()))

        hc = (0.0, 0.0, 1.1)
        sk_back = compute_puppet_shape_keys(geo_back["verts"], "back_hair", hc, 0.22, parallax=back["parallax"])
        sk_bangs = compute_puppet_shape_keys(geo_bangs["verts"], "bangs", hc, 0.22, parallax=bangs["parallax"])
        sk_iris = compute_puppet_shape_keys(geo_iris["verts"], "eye_iris_L", hc, 0.22, parallax=iris["parallax"])
        sk_lid = compute_puppet_shape_keys(
            geo_lid["verts"], "eye_lid_L", hc, 0.22, parallax=lid["parallax"], eye_center_z=geo_scl["center_world"][2],
        )

        self.assertLess(float(sk_back["HeadTurn_L"][:, 0].mean()), 0.0)
        self.assertGreater(float(sk_bangs["HeadTurn_L"][:, 0].mean()), 0.0)
        # Eye lid closes DOWNWARD toward sclera center on blink (negative Z delta!)
        self.assertLess(float(sk_lid["eyeBlinkLeft"][:, 2].mean()), -0.001)
        # Right-handed yaw Y-depth sign: positive-X vertices recede (+Y) on HeadTurn_L!
        head = next(l for l in syn["layers"] if l["role"] == "head_base")
        geo_head = build_curved_card_mesh_data(head["rgba_u8"], 128, 128, height_m=1.6, z_offset_m=0.0, grid_subdiv=8)
        v_head = geo_head["verts"]
        sk_head = compute_puppet_shape_keys(v_head, "head_base", hc, 0.22, parallax=head["parallax"])
        pos_x = v_head[:, 0] > 0.05
        self.assertGreater(float(sk_head["HeadTurn_L"][pos_x, 1].mean()), 0.0)

        # Concentric parallel shells preserve strict front-to-back Y-depth ordering
        v_bangs_same = v_head.copy()
        v_bangs_same[:, 1] -= 0.0245
        v_back_same = v_head.copy()
        v_back_same[:, 1] += 0.0175
        sk_b_same = compute_puppet_shape_keys(v_bangs_same, "bangs", hc, 0.22, parallax=bangs["parallax"])
        sk_k_same = compute_puppet_shape_keys(v_back_same, "back_hair", hc, 0.22, parallax=back["parallax"])
        for k in ("HeadTurn_L", "HeadTurn_R", "HeadPitch_Up", "HeadPitch_Down"):
            self.assertTrue(np.all((v_bangs_same + sk_b_same[k])[:, 1] < (v_head + sk_head[k])[:, 1] - 0.01))
            self.assertTrue(np.all((v_head + sk_head[k])[:, 1] < (v_back_same + sk_k_same[k])[:, 1] - 0.01))

        for k in ("eyeBlinkLeft", "eyeLookInLeft", "eyeLookOutLeft", "eyeLookUpLeft", "eyeLookDownLeft"):
            self.assertIn(k, sk_iris)

        # Adaptive-substep spring hair stays unconditionally stable even at extreme stiffness=60, damping=0.05, fps=12!
        drive = np.concatenate([np.linspace(0.0, 0.6, 20), np.full(80, 0.6)])
        sway = simulate_hair_spring_track(drive, fps=24.0, stiffness=18.0, damping=0.45)
        self.assertGreater(float(np.max(np.abs(sway[:30]))), 0.01)
        self.assertLess(float(np.max(np.abs(sway[-10:]))), 0.01)
        sway_extreme = simulate_hair_spring_track(drive, fps=12.0, stiffness=60.0, damping=0.05)
        self.assertTrue(np.isfinite(sway_extreme).all())
        self.assertLessEqual(float(np.max(np.abs(sway_extreme))), 0.651)

    def test_role_inference_regressions_cjk_and_no_wrap_dilation(self):
        self.assertEqual(infer_layer_role("BackHair_01"), "back_hair")
        self.assertEqual(infer_layer_role("Front_Fringe"), "bangs")
        self.assertEqual(infer_layer_role("Left_Iris"), "eye_iris_L")
        self.assertEqual(infer_layer_role("Right_Sclera"), "eye_sclera_R")
        self.assertEqual(infer_layer_role("pupil_right"), "eye_iris_R")
        self.assertEqual(infer_layer_role("eye_lid_R"), "eye_lid_R")
        self.assertEqual(infer_layer_role("eyebrow_R"), "brow_R")
        self.assertEqual(infer_layer_role("glasses_frame"), "accessory")
        self.assertEqual(infer_layer_role("前髪"), "bangs")
        self.assertEqual(infer_layer_role("左目"), "eye_iris_L")
        self.assertEqual(infer_layer_role("後ろ髪"), "back_hair")

        # Edge-padded dilation must NEVER wrap pixel (0, 0) around to bottom-right (15, 15)!
        img = np.zeros((16, 16, 4), dtype=np.uint8)
        img[0:2, 0:2] = [220, 90, 40, 255]
        dil = dilate_rgb_into_transparent(img, iterations=2)
        self.assertEqual(int(dil[2, 1, 3]), 0)
        self.assertGreater(int(dil[2, 1, 0]), 150)
        self.assertEqual(int(dil[15, 15, 0]), 0)
        self.assertEqual(int(dil[0, 15, 0]), 0)


class ViewCheat3DMathTests(unittest.TestCase):
    def _make_symmetric_head_verts(self):
        pts = []
        for iz in range(17):
            t = iz / 16.0
            z = -0.14 + t * 0.28
            for ia in range(24):
                ang = (ia / 24.0) * 2.0 * math.pi
                r = 0.05 if z < -0.10 else 0.11 * math.sqrt(max(0.02, 1.0 - ((z - 0.02) / 0.13) ** 2))
                pts.append((r * math.sin(ang), -r * math.cos(ang), z))
        return np.array(pts, dtype=np.float32)

    def test_bilateral_symmetry_neck_attenuation_and_tpose_full_body(self):
        verts = self._make_symmetric_head_verts()
        frame = detect_head_facial_frame(verts)
        deltas = compute_3d_view_cheat_deltas(verts, frame, style="ANIME_2D", intensity=1.0)
        self.assertEqual(set(deltas.keys()), set(VIEW_CHEAT_KEYS))

        max_allowed = 0.111 * min(frame["radii"])
        for k, d in deltas.items():
            self.assertTrue(np.isfinite(d).all(), f"Non-finite delta in {k}")
            self.assertLessEqual(float(np.linalg.norm(d, axis=1).max()), max_allowed)
            neck_verts = verts[:, 2] <= frame["neck_z"]
            self.assertTrue(neck_verts.any())
            self.assertLess(float(np.abs(d[neck_verts]).max()), 1e-6, f"Neck tear in {k}")

        yl = deltas["Angelo2D_YawLeft"]
        yr = deltas["Angelo2D_YawRight"]
        self.assertAlmostEqual(float(np.linalg.norm(yl)), float(np.linalg.norm(yr)), places=4)
        self.assertAlmostEqual(float(yl[:, 0].sum()), -float(yr[:, 0].sum()), places=4)

        # T-pose full-body mesh: wide arms at Z=1.35 must NOT inflate head rx or move arm verts!
        head_shifted = verts.copy()
        head_shifted[:, 2] += 1.56
        body_pts = []
        for z in np.linspace(0.0, 1.42, 30):
            for ang in np.linspace(0.0, 2.0 * math.pi, 16, endpoint=False):
                body_pts.append((0.16 * math.sin(ang), 0.10 * math.cos(ang), z))
        # Outstretched T-pose arms reaching X = ±0.85 at Z = 1.38
        for x in np.linspace(-0.85, 0.85, 24):
            if abs(x) > 0.18:
                body_pts.append((x, 0.0, 1.38))
        full_body = np.vstack([head_shifted, np.array(body_pts, dtype=np.float32)])
        fb_frame = detect_head_facial_frame(full_body)
        self.assertTrue(fb_frame["is_full_body"])
        self.assertLess(fb_frame["radii"][0], 0.20, f"Arm span polluted head radius: {fb_frame['radii']}")
        fb_deltas = compute_3d_view_cheat_deltas(full_body, fb_frame, style="ANIME_2D")
        arm_mask = np.abs(full_body[:, 0]) > 0.35
        for k, d in fb_deltas.items():
            self.assertLess(float(np.abs(d[arm_mask]).max()), 1e-6, f"Arm moved in {k}")

        # Explicit angelo_anime_landmarks 3D vector dict takes priority
        lm_frame = detect_head_facial_frame(
            full_body,
            landmarks={
                "part": "FULL_BODY",
                "head_center": [0.0, 0.0, 1.58],
                "head_radii": [0.11, 0.11, 0.13],
                "neck_base": [0.0, 0.0, 1.44],
            },
        )
        self.assertEqual(lm_frame["source"], "angelo_anime_landmarks")
        self.assertAlmostEqual(lm_frame["center"][2], 1.58, places=4)

    def test_360_weights_cross_engine_scripts_and_rig_name_sanitization(self):
        front = camera_angle_cheat_weights(0.0, 0.0, strength=1.0)
        self.assertAlmostEqual(front["Angelo2D_YawLeft"], 0.0, places=5)
        q_left = camera_angle_cheat_weights(math.radians(55.0), 0.0, strength=1.0)
        q_right = camera_angle_cheat_weights(math.radians(-55.0), 0.0, strength=1.0)
        self.assertGreater(q_left["Angelo2D_YawLeft"], 0.85)
        self.assertAlmostEqual(q_left["Angelo2D_YawLeft"], q_right["Angelo2D_YawRight"], places=5)
        back = camera_angle_cheat_weights(math.pi, 0.0, strength=1.0)
        self.assertLess(back["Angelo2D_YawLeft"], 1e-5)

        exprs = blender_simple_driver_exprs()
        self.assertEqual(set(exprs.keys()), set(VIEW_CHEAT_KEYS))

        # Test comment/code injection sanitization in rig_name + engine math accuracy
        evil_name = "Hero\n*/ System.Diagnostics.Process.Start(); //"
        scripts = generate_engine_view_cheat_scripts(evil_name)
        self.assertEqual(set(scripts.keys()), {
            "Angelo2DViewCheat.cs", "angelo_2d_view_cheat.gd",
            "angelo2DViewCheat.js", "angelo_2d_view_cheat_spec.json",
        })
        for fname, txt in scripts.items():
            self.assertNotIn("Process.Start", txt, f"{fname} allowed code injection!")
            for k in VIEW_CHEAT_KEYS:
                self.assertIn(k, txt, f"{fname} missing morph target {k}")

        # Verify Unity yaw sign, Godot scale-safe orthonormalized inverse, Three.js zero per-frame allocs, Unreal LH axes
        self.assertIn("Mathf.Atan2(-localDir.x, localDir.z)", scripts["Angelo2DViewCheat.cs"])
        self.assertIn(".orthonormalized().inverse()", scripts["angelo_2d_view_cheat.gd"])
        js_fn_body = scripts["angelo2DViewCheat.js"].split("export function updateAngelo2DViewCheat")[1]
        self.assertNotIn("new THREE.", js_fn_body)
        ue = json.loads(scripts["angelo_2d_view_cheat_spec.json"])
        self.assertIn("+X forward", ue["coordinate_system"])
        self.assertIn("-Y character left", ue["coordinate_system"])
        self.assertIn("-local_cam_dir.Y", ue["angles"]["yaw"])
        self.assertIn("sin(pitch)", ue["formulas"]["Angelo2D_PitchUp"])


class RegistrySecurityDiscoveryAndCardTests(unittest.TestCase):
    def test_schema_partial_set_params_staging_budget_and_discovery(self):
        self.assertIn("puppet_25d_ops", action_catalog.ACTION_SCHEMAS)
        self.assertEqual(action_signature_card.classify_domain("puppet_25d_ops"), "Rigging, Bones & Weights")
        self.assertGreaterEqual(routing.TOOLSET_VERSION, 74)

        scn_h = "scn:" + "0" * 32 + ":1"
        v_insp = action_catalog.validate_operation({"kind": "puppet_25d_ops", "target": scn_h, "parameters": {"operation": "INSPECT"}})
        self.assertEqual(v_insp["parameters"]["operation"], "INSPECT")

        # Partial SET_PARAMS leaves omitted fields as None (never clobbers!)
        v_set = action_catalog.validate_operation({
            "kind": "puppet_25d_ops", "target": scn_h,
            "parameters": {"operation": "SET_PARAMS", "target_object": "Head", "strength": 0.6},
        })
        self.assertIsNone(v_set["parameters"]["depth_flatten"])
        self.assertIsNone(v_set["parameters"]["max_turn_deg"])
        self.assertIsNone(v_set["parameters"]["style"])

        with self.assertRaises(ValueError):
            action_catalog.validate_operation({"kind": "puppet_25d_ops", "target": scn_h, "parameters": {"operation": "ATTACH_TO_BODY"}})
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "puppet_25d_ops", "target": scn_h,
                "parameters": {"operation": "EXPORT_PSD", "output_path": "bad.txt"},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "puppet_25d_ops", "target": scn_h,
                "parameters": {"operation": "DECOMPOSE_IMAGE", "image_path": "a.png", "output_path": "bad.png"},
            })

        # Fail-closed PREVIEW staging & work counts
        from angelo_agent.v300_path_guard import server_confinement
        staged_ctx = SimpleNamespace(track_id="t1", extras={}, scene=SimpleNamespace(objects={}), objects={}, aliases={})
        with tempfile.TemporaryDirectory() as td:
            with server_confinement(td):
                with self.assertRaises(RefusalError):
                    v4r.v400_apply_scene_or_create_kernel(staged_ctx, {
                        "kind": "puppet_25d_ops", "target": scn_h,
                        "parameters": {"operation": "BUILD_PUPPET", "psd_path": "../../etc/passwd.psd"},
                    })
            if hasattr(os, "symlink"):
                real_p = Path(td) / "real.psd"
                real_p.write_bytes(b"8BPS")
                link_p = Path(td) / "link.psd"
                os.symlink(real_p, link_p)
                with self.assertRaises(RefusalError):
                    v4r.v400_apply_scene_or_create_kernel(staged_ctx, {
                        "kind": "puppet_25d_ops", "target": scn_h,
                        "parameters": {"operation": "BUILD_PUPPET", "psd_path": str(link_p)},
                    })
        queued = v4r.v400_apply_scene_or_create_kernel(staged_ctx, {
            "kind": "puppet_25d_ops", "target": scn_h,
            "parameters": {"operation": "BUILD_PUPPET", "preset": "ANIME_PORTRAIT", "alias": "hero_rig"},
        })
        self.assertTrue(queued["ok"] and queued["preview_only"] and not queued["scene_changed"])
        self.assertEqual(queued["estimated"]["will_create"], ["Angelo_Puppet25D"])
        self.assertGreater(v4r.v400_work_counts("puppet_25d_ops", {"operation": "BUILD_PUPPET"}, (0, 0, 0))[0], 2000)
        self.assertEqual(v4r.v400_work_counts("puppet_25d_ops", {"operation": "INSPECT"}, (0, 0, 0)), (0, 0, 0))

        # Deferred MCP compact payload stays strictly under 16,384 B (16 KiB)
        enc = json.dumps(external_mcp_tools.app_tools("deferred"), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.assertLessEqual(len(enc), 16384, f"Deferred MCP payload {len(enc)} B > 16384 B")

        # Discovery parity across FEATURE, ACTION, palette, migrator, and guides
        for query in ("live2d", "cubism", "2_5d", "guilty_gear"):
            act_res = agent_catalog_ux.search_action_catalog(query, scope="ACTION", limit=6)
            self.assertIn("puppet_25d_ops", [m["kind"] for m in act_res["matches"]], f"ACTION search missed {query!r}")
        feat_res = v330_tools_registry.execute_catalog_search({"query": "live2d", "scope": "FEATURE", "limit": 5})
        self.assertIn("puppet_25d", [m["id"] for m in feat_res["matches"]])
        self.assertIn("anime_toolkit", [c["id"] for c in pal.search_studio_commands("euclid")])
        self.assertTrue(sms.search_migrator_guide("live2d"))
        self.assertTrue(sms.search_migrator_guide("guilty gear"))
        self.assertIn("puppet_25d", {g.id for g in feature_guide.GUIDES})
        self.assertIn("puppet_25d_ops", agent_discovery_guides.BUILTIN_STUDIO_SUMMARY)

    def test_anime_card_ux_tabs_chips_browse_live_tuning_and_two_step_remove(self):
        source = FakeAnimeSource(
            names=("AnimeHead",), engine="BLENDER_EEVEE",
            has_armature=False, puppet_name="HeroPuppet", puppet_layers=15,
            cheat_name="", has_camera=False,
        )
        browsed = []
        source.browse_source = lambda host: (browsed.append(host), (True, "Pick a file"))[1]
        card = anime_card.AnimeCard(source)
        host = FakeHost()
        self.assertEqual(card.active_tab, "SHADING")

        # Switch to 2.5D Puppet tab in LTR & RTL & narrow viewport (zero overflow!)
        card.error = "Old error"
        card.select_target_tab("puppet_25d")
        self.assertEqual(card.active_tab, "PUPPET_25D")
        self.assertEqual(card.error, "")  # Tab switch clears stale error!
        for loc, rw, rh, sc in (("en_US", 1600, 900, 1.0), ("ar_EG", 1600, 900, 1.0), ("en_US", 1024, 700, 2.0)):
            with _patch_locale(loc):
                plan = card.layout(FakeView(), rw, rh, sc, kit.UiState())
                self.assertLessEqual(plan.card[0] + plan.card[2], rw + 1)
                self.assertLessEqual(plan.card[1] + plan.card[3], rh + 1)

        # Browse picker + set_picked_source enables Decompose .PSD for PNG and disables for PSD
        card.act("puppet_browse", None, host)
        self.assertEqual(len(browsed), 1)
        card.set_picked_source("/art/hero.png")
        with _patch_locale("en_US"):
            self.assertIn("puppet_decompose", _hits(card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())))
        card.set_picked_source("/art/hero.psd")
        with _patch_locale("en_US"):
            self.assertNotIn("puppet_decompose", _hits(card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())))

        # Attach to Body enables on Armature-only selection (even with 0 meshes!)
        source.state = anime_card.Snapshot(names=(), has_armature=True, puppet_name="HeroPuppet", puppet_layers=15)
        with _patch_locale("en_US"):
            self.assertIn("puppet_attach_body", _hits(card.layout(FakeView(), 1600, 900, 1.0, kit.UiState())))

        # Two-step destructive Remove confirmation on Puppet tab
        calls_before = len(source.calls)
        card.act("puppet_remove", None, host)
        self.assertEqual(card.confirm_remove, "puppet_remove")
        self.assertEqual(len(source.calls), calls_before)  # Did NOT delete on first click!
        card.act("puppet_remove", None, host)
        self.assertIsNone(card.confirm_remove)
        self.assertEqual(source.calls[-1][0], "puppet_remove")

        # Switch to 2D-Look 3D tab: live SET_PARAMS when cheat_name is active + Reset + two-step Remove
        source.state = anime_card.Snapshot(names=("AnimeHead",), cheat_name="AnimeHead", cheat_style="ANIME_2D", cheat_strength=1.0)
        card.act("tab_select", "VIEW_CHEAT", host)
        self.assertEqual(card.active_tab, "VIEW_CHEAT")
        card.act("cheat_style", "EXPRESSIVE_CEL", host)
        self.assertEqual(source.calls[-1][0], "cheat_tune")
        self.assertEqual(source.calls[-1][1]["cheat_style"], "EXPRESSIVE_CEL")
        card.act("cheat_strength", "1.4", host)
        self.assertEqual(source.calls[-1][0], "cheat_tune")
        self.assertAlmostEqual(source.calls[-1][1]["cheat_strength"], 1.4, places=3)
        card.act("cheat_flatten", "0.25", host)
        self.assertEqual(source.calls[-1][0], "cheat_tune")
        self.assertAlmostEqual(source.calls[-1][1]["cheat_flatten"], 0.25, places=3)
        card.act("cheat_reset", None, host)
        self.assertEqual(source.calls[-1][0], "cheat_tune")
        self.assertEqual(card.cheat_style, "ANIME_2D")
        self.assertEqual(card.cheat_strength, "1.0")
        self.assertEqual(card.cheat_flatten, "0.12")
        # Arm then cancel via another button
        card.act("cheat_remove", None, host)
        self.assertEqual(card.confirm_remove, "cheat_remove")
        card.act("cheat_bake_orbit", None, host)
        self.assertIsNone(card.confirm_remove)
        self.assertEqual(source.calls[-1][0], "cheat_bake_orbit")


if __name__ == "__main__":
    unittest.main()
