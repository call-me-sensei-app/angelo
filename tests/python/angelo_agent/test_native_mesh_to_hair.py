# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Mesh-to-Hair Groom: schemas, card UI, chroma-key split, growth zone, geodesic locks & bust collision."""

import suite_isolation  # noqa: F401

import math
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_keep_clear, card_kit as kit, ui_text  # noqa: E402
from angelo_agent.action_catalog import affected_references, estimated_work, validate_operation  # noqa: E402
from angelo_agent.mesh_to_hair_math import (  # noqa: E402
    build_hair_cards_geometry,
    chroma_key_split_mesh,
    despill_rgb,
    resolve_bust_collisions,
    solve_mesh_to_hair,
)
from angelo_agent.v27_char_card import Snapshot as CharSnap, V27CharCard  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

MESH = "obj:" + "7" * 32 + ":0"
SCALP = "obj:" + "8" * 32 + ":0"
BUST = "obj:" + "9" * 32 + ":0"


def _make_uv_sphere(center, rx, ry, rz, n_lat=14, n_lon=24):
    cx, cy, cz = center
    verts = [[cx, cy, cz + rz]]
    for i in range(1, n_lat):
        phi = math.pi * (i / float(n_lat))
        sp, cp = math.sin(phi), math.cos(phi)
        for j in range(n_lon):
            th = 2.0 * math.pi * (j / float(n_lon))
            verts.append([cx + rx * sp * math.cos(th), cy + ry * sp * math.sin(th), cz + rz * cp])
    verts.append([cx, cy, cz - rz])
    south = len(verts) - 1
    tris = []
    for j in range(n_lon):
        jn = (j + 1) % n_lon
        tris.append([0, 1 + j, 1 + jn])
    for i in range(n_lat - 2):
        r0 = 1 + i * n_lon
        r1 = r0 + n_lon
        for j in range(n_lon):
            jn = (j + 1) % n_lon
            tris.append([r0 + j, r1 + j, r1 + jn])
            tris.append([r0 + j, r1 + jn, r0 + jn])
    last_r = 1 + (n_lat - 2) * n_lon
    for j in range(n_lon):
        jn = (j + 1) % n_lon
        tris.append([last_r + j, south, last_r + jn])
    return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int32)


def _make_bust_and_long_hair():
    """Synthesize a Tripo-style green mannequin bust (head + neck + shoulders) with long layered brown hair."""
    head_v, head_t = _make_uv_sphere((0.0, 0.0, 0.22), 0.09, 0.10, 0.11, n_lat=14, n_lon=24)
    # Torso/shoulders below head (Z in [-0.14, 0.08], wide shoulders rx=0.22).
    torso_v, torso_t = _make_uv_sphere((0.0, 0.0, -0.02), 0.21, 0.10, 0.12, n_lat=12, n_lon=22)
    bust_v = np.vstack([head_v, torso_v])
    bust_t = np.vstack([head_t, torso_t + len(head_v)])

    # Sculpted hair shell: covers crown, back, and sides; hangs long over shoulders to Z=-0.06,
    # leaving front face (Y < -0.04, Z < 0.25) open, with shorter bangs in front!
    n_u, n_v = 24, 16
    hair_verts = []
    for iu in range(n_u):
        # Angle from right-front temple around back to left-front temple (excluding face opening).
        ang = -0.35 * math.pi + (1.70 * math.pi) * (iu / float(n_u - 1))
        # Shorter bangs near front temples, long shoulder-draping hair at sides & back.
        is_front = math.sin(ang) < -0.35
        drop_len = 0.11 if is_front else (0.31 + 0.04 * math.cos(2.0 * ang))
        for iv in range(n_v):
            t = iv / float(n_v - 1)  # 0 = crown root, 1 = hanging tip
            # Wrap smoothly from top crown down around head and past shoulders.
            r_rad = 0.02 + 0.105 * math.sin(min(1.0, t * 1.45) * 0.5 * math.pi)
            if t > 0.55:
                # Flare slightly over shoulders.
                r_rad += 0.045 * ((t - 0.55) / 0.45)
            z = 0.34 - drop_len * (t ** 1.15)
            x = r_rad * math.cos(ang)
            y = r_rad * math.sin(ang)
            hair_verts.append([x, y, z])
    hair_tris = []
    for iu in range(n_u - 1):
        for iv in range(n_v - 1):
            a = iu * n_v + iv
            b = (iu + 1) * n_v + iv
            c = b + 1
            d = a + 1
            hair_tris.append([a, b, c])
            hair_tris.append([a, c, d])
    hair_v = np.asarray(hair_verts, dtype=np.float64)
    hair_t = np.asarray(hair_tris, dtype=np.int32)

    # Fuse into one Tripo-style mesh: lime-green bust + chestnut hair (with subtle green bounce spill at bottom tips!).
    fused_v = np.vstack([bust_v, hair_v])
    fused_t = np.vstack([bust_t, hair_t + len(bust_v)])
    bust_rgb = np.tile(np.array([[0.24, 0.91, 0.22]], dtype=np.float64), (len(bust_t), 1))
    # Add green spill onto lower hair triangles to test despill.
    hair_cent = hair_v[hair_t].mean(axis=1)
    hair_rgb = np.tile(np.array([[0.28, 0.17, 0.10]], dtype=np.float64), (len(hair_t), 1))
    low_tips = hair_cent[:, 2] < 0.08
    hair_rgb[low_tips] = np.array([0.26, 0.34, 0.11])  # contaminated with green bounce light
    fused_rgb = np.vstack([bust_rgb, hair_rgb])
    return fused_v, fused_t, fused_rgb, bust_v, bust_t, hair_v, hair_t


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class FakeCharSource:
    def __init__(self):
        self.calls = []
        self.last_params = None

    def snapshot(self):
        return CharSnap(mesh_name="TripoHairGLB", keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, creature_type, _host=None, params=None):
        self.calls.append((action, creature_type))
        self.last_params = params
        return (True, "success", "Done", "")


class MeshToHairHostTests(unittest.TestCase):
    def test_schema_validation_references_and_estimated_work(self):
        op = validate_operation({
            "kind": "mesh_to_hair_groom", "target": MESH,
            "parameters": {
                "scalp_object": SCALP, "collision_object": BUST,
                "output_mode": "CURVES", "chroma_key_mode": "AUTO",
                "strand_count": 256, "macro_lock_count": 24, "child_multiplier": 12,
                "hair_shader": "PRINCIPLED_HAIR_HUANG",
            },
        })
        self.assertEqual(op["parameters"]["output_mode"], "CURVES")
        self.assertEqual(op["parameters"]["strand_count"], 256)
        refs = affected_references(op)
        self.assertIn(SCALP, refs)
        self.assertIn(BUST, refs)

        work_c = estimated_work(op, {"vertices": 200, "edges": 400, "faces": 200})
        self.assertGreater(work_c["evaluated_vertices"], 200 + 256 * 10)

        op_cards = validate_operation({
            "kind": "mesh_to_hair_groom", "target": MESH,
            "parameters": {"output_mode": "HAIR_CARDS", "strand_count": 128, "segments_per_strand": 10},
        })
        work_cards = estimated_work(op_cards, {"vertices": 100, "edges": 200, "faces": 100})
        self.assertGreater(work_cards["faces"], 100 + 128 * 8)

        with self.assertRaises(ValueError):
            validate_operation({"kind": "mesh_to_hair_groom", "target": MESH, "parameters": {"output_mode": "VOXEL_MESH"}})
        with self.assertRaises(ValueError):
            validate_operation({"kind": "mesh_to_hair_groom", "target": MESH, "parameters": {"strand_count": 4}})

    def test_v27_char_card_mesh_to_hair_action_and_rtl_layout(self):
        src = FakeCharSource()
        card = V27CharCard(src)
        host = FakeHost()
        self.assertIn("mesh_to_hair", card.scene_actions)
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[2], 535)
                self.assertLessEqual(plan.card[3], 760)
        card.act("toggle_hair_cards", None, host)
        self.assertTrue(card.hair_cards_mode)
        card.act("mesh_to_hair", None, host)
        self.assertEqual(src.calls[-1][0], "mesh_to_hair")
        self.assertTrue(src.last_params["hair_cards_mode"])

    def test_chroma_key_split_and_despill(self):
        fused_v, fused_t, fused_rgb, _bv, bt, _hv, ht = _make_bust_and_long_hair()
        hv, h_tri, h_rgb, mv, m_tri, info = chroma_key_split_mesh(
            fused_v, fused_t, fused_rgb, mode="AUTO", key_rgb=(0.22, 0.92, 0.22), threshold=0.36,
        )
        self.assertTrue(info["keyed"])
        self.assertEqual(len(m_tri), len(bt))
        self.assertEqual(len(h_tri), len(ht))
        self.assertGreater(len(hv), 50)
        self.assertGreater(len(mv), 50)

        # Generalized despill removes green bounce spill without greying out warm brown tips.
        contaminated = np.array([[0.26, 0.36, 0.11]], dtype=np.float64)
        cleaned = despill_rgb(contaminated, key_rgb=(0.22, 0.92, 0.22), strength=0.9)
        self.assertLess(cleaned[0, 1], contaminated[0, 1] - 0.10)
        self.assertGreater(cleaned[0, 0], cleaned[0, 1])  # warm brown restored (R > G)

        # AUTO mode leaves a non-green sculpted hair mesh untouched.
        plain_rgb = np.tile(np.array([[0.22, 0.14, 0.09]]), (len(ht), 1))
        _, h_tri2, _, _, m_tri2, info2 = chroma_key_split_mesh(_hv, ht, plain_rgb, mode="AUTO")
        self.assertFalse(info2["keyed"])
        self.assertEqual(len(h_tri2), len(ht))
        self.assertEqual(len(m_tri2), 0)

        # FORCE mode refuses if everything is keyed out.
        all_green = np.tile(np.array([[0.22, 0.92, 0.22]]), (len(ht), 1))
        with self.assertRaises(ValueError):
            chroma_key_split_mesh(_hv, ht, all_green, mode="FORCE")

    def test_end_to_end_fused_tripo_bust_cranial_growth_zone_and_collision(self):
        fused_v, fused_t, fused_rgb, _bv, _bt, _hv, _ht = _make_bust_and_long_hair()
        res = solve_mesh_to_hair(
            fused_v, fused_t, source_tri_rgb=fused_rgb,
            chroma_key_mode="AUTO", strand_count=96, segments_per_strand=12,
            macro_lock_count=16, clump_strength=0.5, collision_margin=0.004,
            sample_albedo=True, despill_strength=0.9, seed=19,
        )
        self.assertTrue(res["key_info"]["keyed"])
        self.assertEqual(res["scalp_source"], "chroma_key_mannequin")
        strands = res["strands"]
        self.assertEqual(strands.shape, (96, 12, 3))
        self.assertTrue(np.all(np.isfinite(strands)))
        # Cranial growth-zone filter: NO follicles should sprout down on the chest/shoulders (Z < 0.05)!
        roots_z = strands[:, 0, 2]
        self.assertGreater(float(roots_z.min()), 0.08, f"Roots sprouted onto bust shoulders: min_z={roots_z.min()}")
        # Strands flow meaningfully downward from crown through the long hair shell.
        self.assertGreater(res["mean_strand_length"], 0.12)
        self.assertGreater(res["max_strand_length"], 0.20)
        # Despilled strand colors remain warm brown (no green-screen spill).
        cols = res["strand_colors"]
        self.assertGreater(float(cols[:, 0].mean()), float(cols[:, 1].mean()))
        self.assertGreaterEqual(res["unique_locks"], 8)

    def test_unwelded_gltf_triangle_soup_preserves_full_geodesic_strand_length(self):
        """Regression: glTF/Tripo imports split vertices along UV/normal seams; welding must keep full length."""
        fused_v, fused_t, fused_rgb, _bv, _bt, _hv, _ht = _make_bust_and_long_hair()
        # Explode every triangle into 3 disconnected duplicate vertices (worst-case glTF UV seam split!).
        soup_v = fused_v[fused_t.ravel()]
        soup_t = np.arange(len(soup_v), dtype=np.int32).reshape(-1, 3)
        res = solve_mesh_to_hair(
            soup_v, soup_t, source_tri_rgb=fused_rgb,
            chroma_key_mode="AUTO", strand_count=72, segments_per_strand=12,
            macro_lock_count=16, collision_margin=0.004, seed=19,
        )
        self.assertTrue(res["key_info"]["keyed"])
        self.assertGreater(res["mean_strand_length"], 0.14, f"Unwelded glTF broke geodesic length: {res['mean_strand_length']}")
        self.assertGreater(res["max_strand_length"], 0.22)

    def test_standalone_wig_synthesizes_cranium_and_builds_hair_cards(self):
        _fv, _ft, _frgb, _bv, _bt, hair_v, hair_t = _make_bust_and_long_hair()
        res = solve_mesh_to_hair(
            hair_v, hair_t, source_tri_rgb=None,
            chroma_key_mode="OFF", strand_count=64, segments_per_strand=10,
            macro_lock_count=12, seed=7,
        )
        self.assertEqual(res["scalp_source"], "synthesized_cranium")
        self.assertEqual(res["strands"].shape, (64, 10, 3))
        self.assertTrue(np.all(np.isfinite(res["strands"])))

        verts, quads, uvs, fcols = build_hair_cards_geometry(
            res["strands"], res["macro_lock_ids"], res["cranial_center"],
            card_width=0.02, strand_colors=res["strand_colors"], max_cards=48,
        )
        self.assertEqual(len(quads), 48 * 9)
        self.assertEqual(len(uvs), len(quads) * 4)
        self.assertEqual(len(fcols), len(quads))
        self.assertTrue(np.all(np.isfinite(verts)))
        self.assertGreaterEqual(float(uvs.min()), 0.0)
        self.assertLessEqual(float(uvs.max()), 1.0)

    def test_bust_collision_push_out_eliminates_penetration(self):
        bust_v, bust_t = _make_uv_sphere((0.0, 0.0, 0.0), 0.15, 0.15, 0.15, n_lat=14, n_lon=24)
        # Create strands rooted outside on top of sphere, intentionally plunging straight inside the sphere.
        n_s, n_p = 12, 8
        strands = np.zeros((n_s, n_p, 3), dtype=np.float64)
        for i in range(n_s):
            ang = 2.0 * math.pi * (i / float(n_s))
            root = np.array([0.08 * math.cos(ang), 0.08 * math.sin(ang), 0.14])
            for k in range(n_p):
                t = k / float(n_p - 1)
                # Deliberately dive inward to radius ~0.10 (deep inside 0.15 sphere!).
                strands[i, k] = root * (1.0 - 0.35 * t) + np.array([0.0, 0.0, -0.05 * t])
        fixed, pushes = resolve_bust_collisions(
            strands, bust_v, bust_t, collision_margin=0.005, cranial_center=np.zeros(3), passes=3,
        )
        self.assertGreater(pushes, 0)
        # Roots remain pinned; pushed points move outward near/outside sphere surface.
        self.assertTrue(np.allclose(fixed[:, 0, :], strands[:, 0, :]))
        r_before = float(np.linalg.norm(strands[:, -1, :], axis=1).min())
        r_after = float(np.linalg.norm(fixed[:, -1, :], axis=1).min())
        self.assertGreater(r_after, r_before + 0.02)


if __name__ == "__main__":
    unittest.main()
