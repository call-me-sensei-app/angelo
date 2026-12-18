# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side pure-Python tests for Angelo's Native Stylized Hair Toolkit.

Covers:
1. Deferred action schemas & specs (stylized_hair_panel, stylized_hair_wall,
   stylized_hair_braid, stylized_hair_highlight): validation, preset defaults,
   ergonomics, cross-field refusals, references, work budgets, and program specs.
2. Zero top-level bpy/numpy imports across spec, math, braid-math, card, and
   wrapped_ops.registry.
3. Curve-to-wall math: arc-length resampling, live weld/snap (endpoint priority,
   interior fallback, endpoints_only), direction alignment, 3+ curve spatial
   ordering, quad wall loft winding & V-aligned UVs.
4. Wall thickness extrusion across all 4 profiles (DIAMOND, CRESCENT, FLAT_RIBBON,
   OVAL) for open and cyclic walls: 100% quads, strict directed half-edge manifold
   orientation, positive signed volume, tapered thickness, and V-aligned UVs.
5. Link-based braid arrays across 2, 3, and 4 strands and all 4 profiles: 100%
   quads, strict directed half-edge manifoldness, twist & weave tightness, V-UVs.
6. Pose Lock exact 4x4 LBS skinning algebra: single-bone, multi-bone weighted
   blend (< 1e-9 m round-trip), non-uniform scale, and singular/zero-weight refusal.
7. HairCard & AnimeCard pure-Python layout (LTR/RTL), folding, choice menus,
   status tuple contract, and scene-action dispatch.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

from collections import Counter
import math
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ADDON_PARENT = HERE.parents[2] / "scripts/addons_core"
sys.path.insert(0, str(ADDON_PARENT))
sys.path.insert(0, str(HERE))

from angelo_agent import (  # noqa: E402
    anime_card,
    card_kit,
    derived_geometry,
    hair_card,
    hair_sculpt_braid_math as braid_math,
    hair_sculpt_math as hmath,
    hair_sculpt_spec as hspec,
    input_policy,
    kind_notes,
    ui_text,
)
from angelo_agent.action_catalog import (  # noqa: E402
    CAPABILITIES,
    affected_references,
    catalog,
    estimated_work,
    resource_dependencies,
    validate_operation,
)
from angelo_agent.program_spec import validate_program  # noqa: E402
from test_native_scatter_card import VIEW  # noqa: E402

HEAD_PTR = "scn:" + "a" * 32 + ":10"
CURVE_A = "scn:" + "a" * 32 + ":11"
CURVE_B = "scn:" + "a" * 32 + ":12"
CURVE_C = "scn:" + "a" * 32 + ":13"
ARM_PTR = "scn:" + "a" * 32 + ":14"
WALL_PTR = "scn:" + "a" * 32 + ":15"
REV = "b" * 64


def _assert_directed_manifold_quads(test_case, verts, faces):
    """Verify 100% quads, valid vertex indices, and exact directed half-edge pairing."""
    test_case.assertGreater(len(faces), 0)
    directed = Counter()
    undirected = Counter()
    n_verts = len(verts)
    for face in faces:
        test_case.assertEqual(len(face), 4)
        test_case.assertEqual(len(set(face)), 4)
        for idx in face:
            test_case.assertGreaterEqual(idx, 0)
            test_case.assertLess(idx, n_verts)
        for i in range(4):
            a, b = face[i], face[(i + 1) % 4]
            directed[(a, b)] += 1
            undirected[(min(a, b), max(a, b))] += 1
    for edge, count in undirected.items():
        test_case.assertEqual(count, 2, f"Non-manifold edge {edge} shared by {count} faces")
    for (a, b), count in directed.items():
        test_case.assertEqual(count, 1, f"Duplicate half-edge {(a, b)}")
        test_case.assertEqual(directed[(b, a)], 1, f"Unpaired or inverted half-edge {(a, b)}")


def _signed_volume(verts, faces):
    """Signed volume of a closed quad mesh (positive when face normals point outward)."""
    vol6 = 0.0
    for a, b, c, d in faces:
        va, vb, vc, vd = verts[a], verts[b], verts[c], verts[d]
        vol6 += hmath.v_dot(va, hmath.v_cross(vb, vc))
        vol6 += hmath.v_dot(va, hmath.v_cross(vc, vd))
    return vol6 / 6.0


def _rot_mat4(rx_deg=0.0, ry_deg=0.0, rz_deg=0.0, tx=0.0, ty=0.0, tz=0.0, sx=1.0, sy=1.0, sz=1.0):
    rx, ry, rz = math.radians(rx_deg), math.radians(ry_deg), math.radians(rz_deg)
    cx, sx_ = math.cos(rx), math.sin(rx)
    cy, sy_ = math.cos(ry), math.sin(ry)
    cz, sz_ = math.cos(rz), math.sin(rz)
    mx = ((1.0, 0.0, 0.0, 0.0), (0.0, cx, -sx_, 0.0), (0.0, sx_, cx, 0.0), (0.0, 0.0, 0.0, 1.0))
    my = ((cy, 0.0, sy_, 0.0), (0.0, 1.0, 0.0, 0.0), (-sy_, 0.0, cy, 0.0), (0.0, 0.0, 0.0, 1.0))
    mz = ((cz, -sz_, 0.0, 0.0), (sz_, cz, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0))
    ms = ((sx, 0.0, 0.0, 0.0), (0.0, sy, 0.0, 0.0), (0.0, 0.0, sz, 0.0), (0.0, 0.0, 0.0, 1.0))
    mt = ((1.0, 0.0, 0.0, tx), (0.0, 1.0, 0.0, ty), (0.0, 0.0, 1.0, tz), (0.0, 0.0, 0.0, 1.0))
    return braid_math.mat4_mul(mt, braid_math.mat4_mul(mz, braid_math.mat4_mul(my, braid_math.mat4_mul(mx, ms))))


class HairSpecAndSchemaTests(unittest.TestCase):
    def test_all_hair_verbs_registered_with_capabilities_notes_and_derived_keep(self):
        action_kinds = {entry["kind"] for entry in catalog()["actions"]}
        for kind in (
            "stylized_hair_panel",
            "stylized_hair_wall",
            "stylized_hair_braid",
            "stylized_hair_highlight",
            "stylized_hair_texture",
        ):
            with self.subTest(kind=kind):
                self.assertIn(kind, action_kinds)
                self.assertIn(kind, CAPABILITIES["kinds"])
                self.assertTrue(bool(kind_notes.note(kind)))
                self.assertIn(kind, derived_geometry.GEOMETRY_KEEPS)

    def test_stylized_hair_panel_validation_and_ergonomics(self):
        op = validate_operation({
            "kind": "stylized_hair_panel",
            "target": None,
            "parameters": {
                "preset": "side_locks",
                "side": "left",
                "head_object": HEAD_PTR,
                "clearance_mm": 8.0,
                "name": "SideLocks",
                "alias": "panel",
            },
        })
        p = op["parameters"]
        self.assertEqual(p["preset"], "SIDE_LOCKS")
        self.assertEqual(p["side"], "LEFT")
        self.assertEqual(affected_references(op), (HEAD_PTR,))
        self.assertEqual(resource_dependencies(op)["references"], [HEAD_PTR])
        self.assertGreater(estimated_work(op)["faces"], 0)

    def test_stylized_hair_wall_validation_and_cross_field_refusals(self):
        valid = validate_operation({
            "kind": "stylized_hair_wall",
            "target": None,
            "parameters": {
                "curves": [CURVE_A, CURVE_B],
                "scalp_object": HEAD_PTR,
                "armature": ARM_PTR,
                "unpose_to_rest": True,
                "profile": "crescent",
                "extrude_thickness": 0.02,
                "alias": "bangs_wall",
            },
        })
        self.assertEqual(valid["parameters"]["profile"], "CRESCENT")
        self.assertEqual(affected_references(valid), (CURVE_A, CURVE_B, HEAD_PTR, ARM_PTR))
        self.assertGreater(estimated_work(valid)["faces"], 0)

        # Inline guide_points only (no curve pointers) is valid when >= 2 curves.
        inline = validate_operation({
            "kind": "stylized_hair_wall",
            "target": None,
            "parameters": {
                "guide_points": [
                    [[-0.08, -0.1, 0.1], [-0.08, -0.12, -0.1]],
                    [[0.08, -0.1, 0.1], [0.08, -0.12, -0.1]],
                ],
                "extrude_thickness": 0.0,
            },
        })
        self.assertEqual(inline["parameters"]["extrude_thickness"], 0.0)

        # <2 total curves must refuse.
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "stylized_hair_wall",
                "target": None,
                "parameters": {"curves": [CURVE_A]},
            })

        # cyclic_u=True with <3 curves must refuse.
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "stylized_hair_wall",
                "target": None,
                "parameters": {"curves": [CURVE_A, CURVE_B], "cyclic_u": True},
            })

        # unpose_to_rest=True without both armature and scalp_object must refuse.
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "stylized_hair_wall",
                "target": None,
                "parameters": {"curves": [CURVE_A, CURVE_B], "unpose_to_rest": True, "scalp_object": HEAD_PTR},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "stylized_hair_wall",
                "target": None,
                "parameters": {"curves": [CURVE_A, CURVE_B], "unpose_to_rest": True, "armature": ARM_PTR},
            })

    def test_stylized_hair_braid_validation_and_mutual_exclusion(self):
        op = validate_operation({
            "kind": "stylized_hair_braid",
            "target": None,
            "parameters": {
                "curve": CURVE_A,
                "scalp_object": HEAD_PTR,
                "link_count": 12,
                "strands": 3,
                "profile": "oval",
                "twist_deg": 45.0,
                "alias": "braid",
            },
        })
        self.assertEqual(op["parameters"]["profile"], "OVAL")
        self.assertEqual(affected_references(op), (CURVE_A, HEAD_PTR))
        self.assertGreater(estimated_work(op)["faces"], 100)

        # Providing both curve and guide_points must refuse.
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "stylized_hair_braid",
                "target": None,
                "parameters": {
                    "curve": CURVE_A,
                    "guide_points": [[0, 0, 0], [0, 0, -0.4]],
                },
            })

    def test_stylized_hair_highlight_validation_presets_and_rgb_coercion(self):
        op = validate_operation({
            "kind": "stylized_hair_highlight",
            "target": WALL_PTR,
            "parameters": {
                "preset": "double_halo",
                "hair_color": [0.2, 0.3, 0.7],  # RGB -> RGBA via ergonomics
            },
        })
        p = op["parameters"]
        self.assertEqual(p["preset"], "DOUBLE_HALO")
        self.assertEqual(p["hair_color"], [0.2, 0.3, 0.7, 1.0])
        # Unspecified overrides stay None so preset defaults (e.g. secondary_strength=0.65) apply!
        self.assertIsNone(p["secondary_strength"])
        self.assertIsNone(p["band_height"])
        preset_vals = hspec.highlight_preset_params("DOUBLE_HALO")
        self.assertAlmostEqual(preset_vals["secondary_strength"], 0.65)
        self.assertEqual(affected_references(op), (WALL_PTR,))

    def test_end_to_end_scene_program_validation(self):
        program = validate_program({
            "mode": "APPLY",
            "write_set": [{"handle": HEAD_PTR, "revision": REV}],
            "operations": [
                {
                    "kind": "stylized_hair_panel",
                    "target": None,
                    "parameters": {"preset": "FRONT_BANGS", "head_object": HEAD_PTR, "alias": "panel"},
                },
                {
                    "kind": "stylized_hair_wall",
                    "target": None,
                    "parameters": {
                        "guide_points": [
                            [[-0.08, -0.11, 0.14], [-0.07, -0.14, 0.02]],
                            [[0.08, -0.11, 0.14], [0.07, -0.14, 0.02]],
                        ],
                        "scalp_object": HEAD_PTR,
                        "profile": "DIAMOND",
                        "extrude_thickness": 0.018,
                        "alias": "bangs",
                    },
                },
                {
                    "kind": "stylized_hair_highlight",
                    "target": "$bangs",
                    "parameters": {"preset": "CRISP_COMB", "hair_color": [0.15, 0.2, 0.45, 1.0]},
                },
                {
                    "kind": "stylized_hair_braid",
                    "target": None,
                    "parameters": {"link_count": 10, "strands": 3, "alias": "braid"},
                },
            ],
        })
        self.assertEqual(len(program["operations"]), 4)

    def test_no_numpy_or_bpy_import_required_in_spec_math_card_and_registry(self):
        code = (
            "import sys\n"
            "sys.modules['numpy'] = None\n"
            "sys.modules['bpy'] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "from angelo_agent import hair_sculpt_spec, hair_sculpt_math, hair_sculpt_braid_math, hair_card\n"
            "from angelo_agent import wrapped_ops, action_catalog\n"
            "reg = wrapped_ops.registry()\n"
            "cat = action_catalog.catalog()\n"
            "assert any(a['kind'] == 'stylized_hair_wall' for a in cat['actions'])\n"
            "assert len(reg) > 0\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)


class CurveWeldWallAndExtrusionMathTests(unittest.TestCase):
    def test_resample_polyline_open_and_cyclic_uniform_spacing(self):
        pts = [(0.0, 0.0, 0.0), (0.2, 0.0, 0.0), (1.0, 0.0, 0.0)]
        out = hmath.resample_polyline(pts, 6, cyclic=False)
        self.assertEqual(len(out), 6)
        self.assertEqual(out[0], (0.0, 0.0, 0.0))
        self.assertEqual(out[-1], (1.0, 0.0, 0.0))
        for i in range(5):
            self.assertAlmostEqual(hmath.v_dist(out[i], out[i + 1]), 0.2, places=6)

        square = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]
        cyc = hmath.resample_polyline(square, 8, cyclic=True)
        self.assertEqual(len(cyc), 8)
        for i in range(8):
            self.assertAlmostEqual(hmath.v_dist(cyc[i], cyc[(i + 1) % 8]), 0.5, places=6)

        with self.assertRaises(ValueError):
            hmath.resample_polyline([(0.0, 0.0, 0.0), (0.0, 0.0, 0.0)], 5)

    def test_weld_curve_points_endpoint_priority_interior_fallback_and_noop(self):
        existing = [[(0.0, 0.0, 0.0), (0.0, 0.0, -0.05), (0.0, 0.0, -0.10)]]
        # Point near both endpoint (0,0,0) (dist 0.010) and interior (0,0,-0.05): endpoint wins within radius.
        new_pts = [(0.008, 0.0, -0.002), (0.004, 0.0, -0.049), (0.5, 0.0, -0.10)]
        welded, snaps = hmath.weld_curve_points(new_pts, existing, weld_radius=0.015)
        self.assertEqual(welded[0], (0.0, 0.0, 0.0))
        self.assertEqual(welded[1], (0.0, 0.0, -0.05))
        self.assertEqual(welded[2], (0.5, 0.0, -0.10))
        self.assertEqual(len(snaps), 2)
        self.assertTrue(snaps[0]["endpoint"])
        self.assertFalse(snaps[1]["endpoint"])

        # endpoints_only skips interior point index 1.
        welded_end, snaps_end = hmath.weld_curve_points(new_pts, existing, weld_radius=0.015, endpoints_only=True)
        self.assertEqual(welded_end[0], (0.0, 0.0, 0.0))
        self.assertEqual(welded_end[1], new_pts[1])
        self.assertEqual(len(snaps_end), 1)

        # Zero weld radius is a no-op.
        unchanged, no_snaps = hmath.weld_curve_points(new_pts, existing, weld_radius=0.0)
        self.assertEqual(unchanged, new_pts)
        self.assertEqual(no_snaps, [])

    def test_align_and_order_curves_fixes_inversion_and_orders_radially_and_linearly(self):
        # Curve 1 runs top->bottom; curve 2 is inverted bottom->top; curve 3 is out of order in X.
        c_left = [(-0.10, -0.12, 0.15), (-0.10, -0.12, -0.15)]
        c_right_inv = [(0.10, -0.12, -0.15), (0.10, -0.12, 0.15)]
        c_mid = [(0.00, -0.14, 0.15), (0.00, -0.14, -0.15)]

        ordered_lin = hmath.align_and_order_curves([c_left, c_right_inv, c_mid], ref_center=None, auto_order=True)
        # All 3 must point downwards (z_tip < z_root), and middle curve must sit between left and right.
        for c in ordered_lin:
            self.assertLess(c[-1][2], c[0][2])
        xs = [c[0][0] for c in ordered_lin]
        self.assertTrue(xs == sorted(xs) or xs == sorted(xs, reverse=True))

        # Radial ordering around origin across front arc (-45°, 0°, +45°).
        arc = [
            [(0.10, -0.10, 0.1), (0.10, -0.10, -0.1)],
            [(-0.10, -0.10, -0.1), (-0.10, -0.10, 0.1)],  # reversed
            [(0.0, -0.14, 0.1), (0.0, -0.14, -0.1)],
        ]
        ordered_rad = hmath.align_and_order_curves(arc, ref_center=(0.0, 0.0, 0.0), auto_order=True)
        for c in ordered_rad:
            self.assertLess(c[-1][2], c[0][2])
        self.assertAlmostEqual(ordered_rad[1][0][0], 0.0, places=6)

    def test_build_quad_wall_data_outward_normals_uvs_and_cyclic(self):
        # 3 curves wrapping front of a head centered at origin.
        curves = [
            [(-0.08, -0.12, 0.14), (-0.08, -0.15, 0.02), (-0.07, -0.14, -0.10)],
            [(0.00, -0.14, 0.15), (0.00, -0.17, 0.02), (0.00, -0.15, -0.11)],
            [(0.08, -0.12, 0.14), (0.08, -0.15, 0.02), (0.07, -0.14, -0.10)],
        ]
        wall = hmath.build_quad_wall_data(curves, samples_v=10, cyclic_u=False, ref_center=(0.0, 0.0, 0.0))
        self.assertEqual(len(wall["verts"]), 3 * 10)
        self.assertEqual(len(wall["faces"]), 2 * 9)
        self.assertEqual(len(wall["face_uvs"]), len(wall["faces"]))
        # Every face normal must point outward from origin (dot > 0).
        for a, b, c, d in wall["faces"]:
            verts = wall["verts"]
            center = hmath.v_scale(
                hmath.v_add(hmath.v_add(verts[a], verts[b]), hmath.v_add(verts[c], verts[d])), 0.25,
            )
            n = hmath.v_norm(hmath.v_cross(hmath.v_sub(verts[c], verts[a]), hmath.v_sub(verts[d], verts[b])))
            self.assertGreater(hmath.v_dot(n, center), 0.0)
        # V-aligned UVs span [0, 1] in both U and V.
        us = [uv[0] for fuv in wall["face_uvs"] for uv in fuv]
        vs = [uv[1] for fuv in wall["face_uvs"] for uv in fuv]
        self.assertAlmostEqual(min(us), 0.0, places=6)
        self.assertAlmostEqual(max(us), 1.0, places=6)
        self.assertAlmostEqual(min(vs), 0.0, places=6)
        self.assertAlmostEqual(max(vs), 1.0, places=6)

        # Cyclic wall with 4 curves around head.
        ring_curves = [
            [(0.12 * math.cos(a), 0.12 * math.sin(a), 0.10), (0.14 * math.cos(a), 0.14 * math.sin(a), -0.10)]
            for a in (0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi)
        ]
        cyc = hmath.build_quad_wall_data(ring_curves, samples_v=8, cyclic_u=True, ref_center=(0.0, 0.0, 0.0))
        self.assertEqual(len(cyc["faces"]), 4 * 7)

        # Cyclic with 2 curves must refuse.
        with self.assertRaises(ValueError):
            hmath.build_quad_wall_data(curves[:2], samples_v=8, cyclic_u=True)

    def test_extrude_wall_data_all_profiles_open_and_cyclic_manifold_and_taper(self):
        curves = [
            [(-0.07, -0.12, 0.14), (-0.07, -0.14, 0.00), (-0.06, -0.13, -0.14)],
            [(0.07, -0.12, 0.14), (0.07, -0.14, 0.00), (0.06, -0.13, -0.14)],
        ]
        wall = hmath.build_quad_wall_data(curves, samples_v=12, cyclic_u=False, ref_center=(0.0, 0.0, 0.0))
        for profile in hspec.HAIR_PROFILES:
            with self.subTest(profile=profile):
                ext = hmath.extrude_wall_data(
                    wall["verts"], wall["n_u"], wall["n_v"],
                    thickness=0.024, profile=profile, root_taper=0.72, tip_taper=0.10,
                    cyclic_u=False, ref_center=(0.0, 0.0, 0.0),
                )
                _assert_directed_manifold_quads(self, ext["verts"], ext["faces"])
                self.assertEqual(len(ext["faces"]), len(ext["face_uvs"]))
                self.assertGreater(_signed_volume(ext["verts"], ext["faces"]), 0.0)
                # Verify tip thickness is strictly thinner than mid-shaft thickness.
                n_u, n_v = ext["n_u"], ext["n_v"]
                n_grid = n_u * n_v
                mid_iu = n_u // 2
                mid_iv = n_v // 3
                mid_th = hmath.v_dist(
                    ext["verts"][mid_iv * n_u + mid_iu],
                    ext["verts"][n_grid + mid_iv * n_u + mid_iu],
                )
                tip_th = hmath.v_dist(
                    ext["verts"][(n_v - 1) * n_u + mid_iu],
                    ext["verts"][n_grid + (n_v - 1) * n_u + mid_iu],
                )
                self.assertLess(tip_th, mid_th * 0.4)

        # Cyclic solid shell extrusion must also be strictly directed-manifold with positive volume.
        ring_curves = [
            [(0.12 * math.cos(a), 0.12 * math.sin(a), 0.10), (0.14 * math.cos(a), 0.14 * math.sin(a), -0.10)]
            for a in (0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi)
        ]
        cyc_wall = hmath.build_quad_wall_data(ring_curves, samples_v=8, cyclic_u=True, ref_center=(0.0, 0.0, 0.0))
        cyc_ext = hmath.extrude_wall_data(
            cyc_wall["verts"], cyc_wall["n_u"], cyc_wall["n_v"],
            thickness=0.015, profile="CRESCENT", cyclic_u=True, ref_center=(0.0, 0.0, 0.0),
        )
        _assert_directed_manifold_quads(self, cyc_ext["verts"], cyc_ext["faces"])
        self.assertGreater(_signed_volume(cyc_ext["verts"], cyc_ext["faces"]), 0.0)


class BraidAndPoseLockMathTests(unittest.TestCase):
    def test_build_braid_link_data_strands_profiles_and_manifold_quads(self):
        spine = [
            (0.0, -0.05, 0.0),
            (0.03, -0.08, -0.15),
            (-0.02, -0.06, -0.30),
            (0.01, -0.04, -0.45),
        ]
        for strands in (2, 3, 4):
            for profile in hspec.HAIR_PROFILES:
                with self.subTest(strands=strands, profile=profile):
                    data = hmath.build_braid_link_data(
                        spine, link_count=8, strands=strands, width=0.055, thickness=0.028,
                        twist_deg=90.0 if strands == 3 else 0.0,
                        weave_tightness=0.9, root_taper=0.85, tip_taper=0.14,
                        profile=profile, ref_center=(0.0, 0.0, 0.1),
                    )
                    _assert_directed_manifold_quads(self, data["verts"], data["faces"])
                    self.assertEqual(len(data["faces"]), len(data["face_uvs"]))
                    vs = [uv[1] for fuv in data["face_uvs"] for uv in fuv]
                    self.assertLessEqual(min(vs), 0.01)
                    self.assertGreaterEqual(max(vs), 0.99)
                    self.assertGreater(_signed_volume(data["verts"], data["faces"]), 0.0)

        with self.assertRaises(ValueError):
            hmath.build_braid_link_data(spine, link_count=1)
        with self.assertRaises(ValueError):
            hmath.build_braid_link_data(spine, strands=5)

    def test_pose_lock_lbs_exact_inverse_single_multi_bone_and_refusals(self):
        m_neck = _rot_mat4(rx_deg=18.0, ry_deg=-12.0, rz_deg=24.0, tx=0.02, ty=-0.01, tz=0.03)
        m_head = _rot_mat4(rx_deg=-25.0, ry_deg=16.0, rz_deg=-30.0, tx=-0.03, ty=0.04, tz=0.01)
        m_scal = _rot_mat4(rx_deg=10.0, ry_deg=5.0, rz_deg=-8.0, tx=0.01, ty=0.02, tz=-0.02, sx=1.15, sy=0.92, sz=1.08)

        # Single-bone and 3-bone weighted blends across arbitrary rest points: round-trip < 1e-9 m (< 0.001 mm).
        test_weights = [
            [(1.0, m_head)],
            [(0.35, m_neck), (0.65, m_head)],
            [(0.2, m_neck), (0.5, m_head), (0.3, m_scal)],
            [(0.4, m_neck), (0.8, m_head)],  # Unnormalized weights must normalize identically to Blender LBS.
        ]
        rest_pts = [
            (0.0, -0.14, 1.56),
            (0.11, -0.05, 1.62),
            (-0.09, 0.10, 1.48),
        ]
        for weights in test_weights:
            m_lbs = braid_math.lbs_compose_matrix(weights)
            for p_rest in rest_pts:
                p_posed = braid_math.mat4_transform_point(m_lbs, p_rest)
                recovered = braid_math.lbs_invert_point(p_posed, weights)
                self.assertLess(hmath.v_dist(p_rest, recovered), 1e-9)

        # Singular / collapsed-scale matrix must refuse.
        singular = _rot_mat4(sx=0.0, sy=1.0, sz=1.0)
        with self.assertRaises(ValueError):
            braid_math.lbs_invert_point((0.0, 0.0, 1.5), [(1.0, singular)])

        # Zero / empty weights must refuse.
        with self.assertRaises(ValueError):
            braid_math.lbs_invert_point((0.0, 0.0, 1.5), [(0.0, m_head)])
        with self.assertRaises(ValueError):
            braid_math.lbs_invert_point((0.0, 0.0, 1.5), [])


class _FakeHairSource:
    def __init__(self, snapshot=None, reply=(True, "Done")):
        self._snapshot = snapshot or hair_card.Snapshot(names=("HeroHead", "GuideA", "GuideB"), curve_count=2, mesh_count=1)
        self.reply = reply
        self.calls = []

    def snapshot(self):
        return self._snapshot

    def apply(self, action, options, host):
        self.calls.append((action, dict(options)))
        return self.reply


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason):
        self.closed = reason


class HairCardAndAnimeCardTests(unittest.TestCase):
    def setUp(self):
        hair_card.SESSION["collapsed"] = None
        hair_card.SESSION["anchor"] = None

    def tearDown(self):
        hair_card.SESSION["collapsed"] = None
        hair_card.SESSION["anchor"] = None

    def test_hair_card_layout_ltr_and_rtl_expanded_folded_and_pose_locked(self):
        ui = card_kit.UiState()
        for pose_locked in (False, True):
            src = _FakeHairSource(hair_card.Snapshot(
                names=("StylizedHairWall", "Guide1", "Guide2", "Guide3"),
                curve_count=2, mesh_count=1, wall_count=1,
                pose_locked=pose_locked,
                pose_armature="HeroRig" if pose_locked else "",
            ))
            card = hair_card.HairCard(src)
            for rtl in (False, True):
                with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                    plan_open = card.layout(VIEW, 1280, 900, 1.0, ui)
                    self.assertGreater(plan_open.card[2], 0)
                    self.assertGreater(plan_open.card[3], 0)
                    if not pose_locked:
                        # Calm default card height fits cleanly without scrolling on 1280x680!
                        self.assertLessEqual(plan_open.card[3], 540.0)
                    actions = plan_open.hit_actions()
                    self.assertIn("move", actions)
                    self.assertIn("draw_guides", actions)
                    self.assertIn("bridge_wall", actions)
                    self.assertIn("thicken_wall", actions)
                    self.assertIn("toggle_panels", actions)
                    self.assertIn("toggle_pose", actions)
                    self.assertIn("hair_color", actions)
                    self.assertIn("apply_highlight", actions)
                    self.assertIn("hair_texture", actions)
                    if pose_locked:
                        self.assertIn("pose_bake_rest", actions)
                        self.assertIn("pose_unlock", actions)
                    else:
                        # Disclosing panels & pose reveals Add Drawing Panel, Generate Braid, and Lock Pose.
                        card.panels_open = True
                        card.pose_open = True
                        plan_disclosed = card.layout(VIEW, 1280, 900, 1.0, ui)
                        disc_actions = plan_disclosed.hit_actions()
                        self.assertIn("add_panel", disc_actions)
                        self.assertIn("make_braid", disc_actions)
                        self.assertIn("pose_lock", disc_actions)
                        card.panels_open = False
                        card.pose_open = False

                    # Folded card keeps move, collapse & done hits and stays compact.
                    card.fold.folded = True
                    plan_folded = card.layout(VIEW, 1280, 900, 1.0, ui)
                    self.assertLess(plan_folded.card[3], plan_open.card[3])
                    self.assertIn("move", plan_folded.hit_actions())
                    self.assertIn("collapse", plan_folded.hit_actions())
                    self.assertIn("done", plan_folded.hit_actions())
                    card.fold.folded = False

    def test_texture_sidebar_opens_from_card_and_releases_host(self):
        src = _FakeHairSource()
        host = _FakeHost()
        hair_card.HairCard(src).act("hair_texture", None, host)
        self.assertEqual(src.calls[-1][0], "hair_texture")
        self.assertEqual(host.closed, "hair_texture")

    def test_hair_card_drag_and_undrag_clamp_in_view(self):
        ui = card_kit.UiState()
        src = _FakeHairSource(hair_card.Snapshot(names=("HeroHead",), mesh_count=1))
        card = hair_card.HairCard(src)
        plan0 = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertIsNone(hair_card.SESSION["anchor"])
        card.drag(120.0, 760.0)
        self.assertEqual(hair_card.SESSION["anchor"], (120.0, 140.0))
        plan_dragged = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertAlmostEqual(plan_dragged.card[0], 120.0, delta=1.0)
        # Dragged far off-screen must clamp safely inside the viewport.
        card.drag(5000.0, -500.0)
        plan_clamped = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertLessEqual(plan_clamped.card[0] + plan_clamped.card[2], 1280.0)
        self.assertGreaterEqual(plan_clamped.card[1], 0.0)
        card.undrag()
        self.assertIsNone(hair_card.SESSION["anchor"])
        plan_reset = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertAlmostEqual(plan_reset.card[0], plan0.card[0], delta=1.0)

    def test_hair_card_character_only_snapshot_disables_thicken_and_swatch_forwards(self):
        ui = card_kit.UiState()
        # Selecting only a rigged/landmark head mesh disables Thicken Wall (E) to protect the head!
        src_head = _FakeHairSource(hair_card.Snapshot(
            names=("HeroHead",), mesh_count=1, wall_count=0, character_only=True,
        ))
        card = hair_card.HairCard(src_head)
        plan = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertFalse(src_head.snapshot().has_walls)
        self.assertNotIn("thicken_wall", plan.hit_actions())

        # Selecting a hair wall re-enables Thicken Wall (E).
        src_wall = _FakeHairSource(hair_card.Snapshot(
            names=("StylizedHairWall",), mesh_count=1, wall_count=1, character_only=False,
        ))
        card2 = hair_card.HairCard(src_wall)
        plan2 = card2.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertIn("thicken_wall", plan2.hit_actions())

        # Choosing Rose swatch forwards hair_color="ROSE" and draw_guides closes the card!
        host = _FakeHost()
        card2.act("hair_color", "ROSE", host)
        card2.act("apply_highlight", None, host)
        self.assertEqual(src_wall.calls[-1][1]["hair_color"], "ROSE")
        card2.act("draw_guides", None, host)
        self.assertEqual(host.closed, "draw_guides")

    def test_hair_card_actions_choices_status_tuple_and_close(self):
        src = _FakeHairSource(reply=(True, "Bridged 2 guide curves"))
        card = hair_card.HairCard(src)
        host = _FakeHost()

        # Choice menu open / Esc closes choice without closing card.
        card.act("choice_open", "highlight_preset", host)
        self.assertEqual(card.open_choice, "highlight_preset")
        card.act("done", None, host)
        self.assertIsNone(card.open_choice)
        self.assertIsNone(host.closed)

        # Selecting profile/hair_color/panel/highlight updates state and passes to source.apply.
        card.act("profile", "CRESCENT", host)
        card.act("hair_color", "BLONDE", host)
        card.act("panel_preset", "BACK_SHELL", host)
        card.act("highlight_preset", "DOUBLE_HALO", host)
        card.act("bridge_wall", None, host)
        self.assertEqual(src.calls[-1], ("bridge_wall", {
            "profile": "CRESCENT",
            "hair_color": "BLONDE",
            "panel_preset": "BACK_SHELL",
            "highlight_preset": "DOUBLE_HALO",
        }))
        self.assertEqual(card.status, ("success", "Bridged 2 guide curves", ""))
        self.assertEqual(card.error, "")

        # Empty success message clears status to None (status-contract invariant).
        src.reply = (True, "")
        card.act("add_panel", None, host)
        self.assertIsNone(card.status)

        # Failure sets error and clears status.
        src.reply = (False, "Linked mesh cannot be edited")
        card.act("thicken_wall", None, host)
        self.assertIsNone(card.status)
        self.assertEqual(card.error, "Linked mesh cannot be edited")

        # Done with no open choice closes the card.
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")

    def test_holding_tools_classification_and_multi_wall_unbridged_selection(self):
        self.assertIn("angelo.stylized_hair_draw", input_policy.HOLDING_TOOLS)

        # Draw 2 curves -> bridge Wall 1 -> unbridged clears cleanly.
        batch1, rem1 = hmath.next_bridge_selection(["G1", "G2"], [], keep_last=False)
        self.assertEqual(batch1, ["G1", "G2"])
        self.assertEqual(rem1, [])

        # Pressing F again with 0 new unbridged curves refuses (never re-merges G1/G2!).
        batch_empty, rem_empty = hmath.next_bridge_selection(rem1, [], keep_last=False)
        self.assertEqual(batch_empty, [])
        self.assertEqual(rem_empty, [])

        # Draw 2 new curves -> bridge Wall 2 -> ONLY G3 & G4 bridge; Shift+F keeps G4 for chaining!
        batch2, rem2 = hmath.next_bridge_selection(["G3", "G4"], [], keep_last=True)
        self.assertEqual(batch2, ["G3", "G4"])
        self.assertEqual(rem2, ["G4"])

        # Drawing G5 after Shift+F chains seamlessly with G4!
        batch3, rem3 = hmath.next_bridge_selection(rem2 + ["G5"], [], keep_last=False)
        self.assertEqual(batch3, ["G4", "G5"])
        self.assertEqual(rem3, [])

    def test_anime_card_exposes_hair_highlight_and_toolkit_crosslink(self):
        self.assertIn("apply_hair_highlight", anime_card.AnimeCard.scene_actions)
        self.assertIn("open_hair_toolkit", anime_card.AnimeCard.scene_actions)


if __name__ == "__main__":
    unittest.main()
