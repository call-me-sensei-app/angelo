# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python unit tests for Angelo 2.4.0 Stylized Hair lock & schema upgrades (no bpy required)."""

import suite_isolation  # noqa: F401

from collections import Counter
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    card_kit,
    hair_card,
    hair_profile_editor as prof_ed,
    hair_sculpt_branch_math as hbranch,
    hair_sculpt_lock_math as hlock,
    hair_sculpt_mask_trace as mtrace,
    hair_sculpt_math as hmath,
    hair_sculpt_mesh_brush as mbrush,
    hair_sculpt_profiles as hprof,
    hair_sculpt_spec as hspec,
    hair_sculpt_spec_refs as hrefs,
    hair_sculpt_spec_runner as hrunner,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.action_catalog import affected_references, validate_operation  # noqa: E402
from test_native_scatter_card import VIEW  # noqa: E402

HEAD_PTR = "scn:" + "a" * 32 + ":10"
EAR_PTR = "scn:" + "a" * 32 + ":11"
CURVE_A = "scn:" + "a" * 32 + ":12"
WALL_PTR = "scn:" + "a" * 32 + ":13"


def _is_closed_manifold(faces):
    """Return True iff every undirected edge is shared by 2 faces with opposite half-edge directions."""
    undir = Counter()
    directed = Counter()
    for poly in faces:
        n = len(poly)
        if n < 3 or len(set(poly)) != n:
            return False
        for i in range(n):
            a, b = poly[i], poly[(i + 1) % n]
            undir[(min(a, b), max(a, b))] += 1
            directed[(a, b)] += 1
    if not undir or any(c != 2 for c in undir.values()):
        return False
    return all(directed[(b, a)] == 1 for (a, b) in directed)


def _min_poly_area(verts, faces):
    best = float("inf")
    for poly in faces:
        a = verts[poly[0]]
        area = 0.0
        for i in range(1, len(poly) - 1):
            b, c = verts[poly[i]], verts[poly[i + 1]]
            ab = hmath.v_sub(b, a)
            ac = hmath.v_sub(c, a)
            area += 0.5 * hmath.v_len(hmath.v_cross(ab, ac))
        best = min(best, area)
    return best


def _two_curve_grid(n_v=12):
    c1 = [(-0.025, -0.11 - 0.01 * math.sin(math.pi * i / (n_v - 1)), 0.08 - 0.18 * i / (n_v - 1)) for i in range(n_v)]
    c2 = [(0.025, -0.11 - 0.01 * math.sin(math.pi * i / (n_v - 1)), 0.08 - 0.18 * i / (n_v - 1)) for i in range(n_v)]
    return hmath.build_quad_wall_data([c1, c2], samples_v=n_v, cyclic_u=False, ref_center=(0.0, 0.0, 0.0))


class TestHairLockMathUpgrades(unittest.TestCase):
    def test_tip_collapse_produces_closed_manifold_razor_tip(self):
        wall = _two_curve_grid(n_v=12)
        blunt = hmath.extrude_wall_data(wall["verts"], wall["n_u"], wall["n_v"], thickness=0.016, profile="DIAMOND")
        razor = hlock.extrude_wall_enhanced(
            wall["verts"], wall["n_u"], wall["n_v"],
            thickness=0.016, profile="DIAMOND", tip_collapse=True, compact_profile=True,
        )
        self.assertTrue(razor["tip_collapsed"])
        self.assertTrue(_is_closed_manifold(razor["faces"]))
        self.assertGreater(_min_poly_area(razor["verts"], razor["faces"]), 1e-10)
        self.assertLess(len(razor["verts"]), len(blunt["verts"]))
        # Tip triangles converge onto a single welded razor vertex.
        tip_idx = len(razor["verts"]) - 1
        tip_tris = [f for f in razor["faces"] if tip_idx in f]
        self.assertGreaterEqual(len(tip_tris), 6)
        self.assertTrue(all(len(f) == 3 for f in tip_tris))
        # Ring groups cover every vertex exactly once.
        seen = [vi for _vf, idxs in razor["ring_groups"] for vi in idxs]
        self.assertEqual(sorted(seen), list(range(len(razor["verts"]))))

    def test_compact_profile_cuts_polygon_count_and_stays_manifold(self):
        wall = _two_curve_grid(n_v=10)
        for profile in ("DIAMOND", "CRESCENT", "OVAL", "FLAT_RIBBON"):
            full = hlock.extrude_wall_enhanced(
                wall["verts"], wall["n_u"], wall["n_v"], thickness=0.016, profile=profile, compact_profile=False,
            )
            compact = hlock.extrude_wall_enhanced(
                wall["verts"], wall["n_u"], wall["n_v"], thickness=0.016, profile=profile, compact_profile=True,
            )
            self.assertTrue(_is_closed_manifold(full["faces"]), profile)
            self.assertTrue(_is_closed_manifold(compact["faces"]), profile)
            self.assertLess(len(compact["faces"]), len(full["faces"]), profile)

    def test_preserve_drawn_width_disables_hidden_lower_shrink(self):
        wall = _two_curve_grid(n_v=12)
        legacy = hlock.extrude_wall_enhanced(
            wall["verts"], wall["n_u"], wall["n_v"],
            thickness=0.014, profile="DIAMOND", tip_taper=0.09, preserve_drawn_width=False, compact_profile=True,
        )
        preserved = hlock.extrude_wall_enhanced(
            wall["verts"], wall["n_u"], wall["n_v"],
            thickness=0.014, profile="DIAMOND", tip_taper=0.09, preserve_drawn_width=True, compact_profile=True,
        )
        # Measure X span on the final row (v=1.0) — original curves are 0.050m wide from root to tip!
        n_u = preserved["n_u"]
        last_row_start = (preserved["n_v"] - 1) * n_u
        leg_xs = [legacy["verts"][last_row_start + iu][0] for iu in range(n_u)]
        pre_xs = [preserved["verts"][last_row_start + iu][0] for iu in range(n_u)]
        self.assertLess(max(leg_xs) - min(leg_xs), 0.025)
        self.assertAlmostEqual(max(pre_xs) - min(pre_xs), 0.050, delta=0.002)

        # Combining preserve_drawn_width=True with tip_collapse=True keeps penultimate row width & welds final tip!
        both = hlock.extrude_wall_enhanced(
            wall["verts"], wall["n_u"], wall["n_v"],
            thickness=0.014, profile="DIAMOND", tip_collapse=True, preserve_drawn_width=True, compact_profile=True,
        )
        self.assertTrue(_is_closed_manifold(both["faces"]))
        pen_start = (both["n_v"] - 2) * both["n_u"]
        pen_xs = [both["verts"][pen_start + iu][0] for iu in range(both["n_u"])]
        self.assertAlmostEqual(max(pen_xs) - min(pen_xs), 0.050, delta=0.002)

    def test_cyclic_close_top_pole_is_watertight_manifold(self):
        curves = []
        for k in range(6):
            th = (2.0 * math.pi * k) / 6.0
            pts = []
            for iv in range(8):
                vf = iv / 7.0
                r = 0.03 + 0.08 * math.sin(0.5 * math.pi * vf)
                z = 0.12 - 0.22 * vf
                pts.append((r * math.sin(th), -r * math.cos(th), z))
            curves.append(pts)
        wall = hmath.build_quad_wall_data(curves, samples_v=8, cyclic_u=True, ref_center=(0.0, 0.0, 0.0))
        dome = hlock.extrude_wall_enhanced(
            wall["verts"], wall["n_u"], wall["n_v"],
            thickness=0.014, profile="DIAMOND", cyclic_u=True, close_top_pole=True, compact_profile=True,
        )
        self.assertTrue(_is_closed_manifold(dome["faces"]))
        self.assertGreater(_min_poly_area(dome["verts"], dome["faces"]), 1e-10)

    def test_single_spine_rails_head_oriented_without_twist(self):
        spine = [(0.02 * math.sin(i * 0.35), -0.11 - 0.015 * math.sin(math.pi * i / 9.0), 0.10 - 0.022 * i)
                 for i in range(10)]
        rails = hlock.build_single_spine_rails(
            spine, 0.045, n_u=3, root_scale=0.65, tip_scale=0.05, arch_ratio=0.12, ref_center=(0.0, 0.0, 0.0),
        )
        self.assertEqual(len(rails), 3)
        self.assertEqual(len(rails[0]), 10)
        # Adjacent left->right cross vectors must stay consistently aligned (no flip/twist!).
        prev_span = None
        for i in range(10):
            span = hmath.v_norm(hmath.v_sub(rails[2][i], rails[0][i]))
            if prev_span is not None:
                self.assertGreater(hmath.v_dot(span, prev_span), 0.6)
            prev_span = span
        # Mid rail arches outward relative to chord midpoint.
        mid_chord = hmath.v_lerp(rails[0][4], rails[2][4], 0.5)
        arch_vec = hmath.v_sub(rails[1][4], mid_chord)
        out_dir = hmath.v_norm(spine[4])
        self.assertGreater(hmath.v_dot(arch_vec, out_dir), 0.0)


class TestHairUpgradeSchemas(unittest.TestCase):
    def test_single_spine_and_collision_objects_validation(self):
        # Single curve allowed iff single_spine_width > 0 and cyclic_u is False.
        op = validate_operation({
            "kind": "stylized_hair_wall",
            "target": None,
            "parameters": {
                "curves": [CURVE_A],
                "scalp_object": HEAD_PTR,
                "collision_objects": [EAR_PTR],
                "single_spine_width": 0.042,
                "tip_collapse": True,
                "compact_profile": True,
                "preserve_drawn_width": True,
                "root_exempt_v": 0.18,
                "rigid_ring_clearance": True,
                "crown_normal_mix": 0.85,
                "layer_name": "L5_Outer",
            },
        })
        p = op["parameters"]
        self.assertTrue(p["tip_collapse"] and p["compact_profile"] and p["rigid_ring_clearance"])
        self.assertEqual(p["layer_name"], "L5_Outer")
        self.assertEqual(affected_references(op), (CURVE_A, HEAD_PTR, EAR_PTR))

        # Single curve with cyclic_u=True must still refuse!
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "stylized_hair_wall",
                "target": None,
                "parameters": {"curves": [CURVE_A], "single_spine_width": 0.04, "cyclic_u": True},
            })

    def test_layer_shell_highlight_dome_and_outline_schemas(self):
        panel_op = validate_operation({
            "kind": "stylized_hair_panel",
            "target": None,
            "parameters": {"preset": "layer_shell", "head_object": HEAD_PTR, "clearance_mm": 48.0},
        })
        self.assertEqual(panel_op["parameters"]["preset"], "LAYER_SHELL")
        self.assertEqual(panel_op["parameters"]["clearance_mm"], 48.0)
        self.assertIn("LAYER_SHELL", hspec.PANEL_PRESETS)

        hl_op = validate_operation({
            "kind": "stylized_hair_highlight",
            "target": WALL_PTR,
            "parameters": {
                "projection_mode": "head_dome",
                "head_center": [0.0, 0.0, 1.52],
                "dome_height": 0.25,
                "strand_crevice_strength": 0.42,
            },
        })
        self.assertEqual(hl_op["parameters"]["projection_mode"], "HEAD_DOME")
        self.assertAlmostEqual(hl_op["parameters"]["strand_crevice_strength"], 0.42)

        braid_op = validate_operation({
            "kind": "stylized_hair_braid",
            "target": None,
            "parameters": {"scalp_object": HEAD_PTR, "collision_objects": [EAR_PTR]},
        })
        self.assertEqual(affected_references(braid_op), (HEAD_PTR, EAR_PTR))

        out_op = validate_operation({
            "kind": "anime_outline",
            "target": WALL_PTR,
            "parameters": {"thickness": 0.003, "even_offset": False, "thickness_clamp": 1.25},
        })
        self.assertIs(out_op["parameters"]["even_offset"], False)
        self.assertAlmostEqual(out_op["parameters"]["thickness_clamp"], 1.25)

        out_default = validate_operation({
            "kind": "anime_outline",
            "target": WALL_PTR,
            "parameters": {"thickness": 0.004},
        })
        self.assertIsNone(out_default["parameters"]["even_offset"])
        self.assertAlmostEqual(out_default["parameters"]["thickness_clamp"], 1.0)


class TestHumanArtistHairMathAndCard(unittest.TestCase):
    def test_custom_2d_profiles_3stage_morph_and_profile_editor(self):
        base = hprof.normalize_profile_2d("TRIANGLE")
        self.assertEqual(len(base), 3)
        added = hprof.insert_profile_point(base, 0.0, -0.35)
        self.assertEqual(len(added), 4)
        moved = hprof.move_profile_point(added, 1, 0.13, 0.87, snap_step=0.05)
        self.assertAlmostEqual(moved[1][0], 0.15, places=5)
        trimmed = hprof.delete_profile_point(moved, 3)
        self.assertEqual(len(trimmed), 3)
        with self.assertRaises(ValueError):
            hprof.delete_profile_point(trimmed, 0)

        spine = [(0.02, -0.11, 0.10 - 0.24 * i / 11.0) for i in range(12)]
        for preset in hprof.CUSTOM_PROFILE_PRESETS:
            mesh = hprof.sweep_custom_profile_lock(spine, 0.042, 0.016, profile_root=preset, tip_collapse=True)
            self.assertTrue(_is_closed_manifold(mesh["faces"]), preset)
            self.assertGreater(_min_poly_area(mesh["verts"], mesh["faces"]), 1e-10, preset)

        # 3-stage Root -> Mid -> Tip profile morph with different vertex counts!
        morphed = hprof.sweep_custom_profile_lock(
            spine, 0.046, 0.018, profile_root="TRIANGLE", profile_mid="STAR", profile_tip="OVAL", tip_collapse=True,
        )
        self.assertTrue(_is_closed_manifold(morphed["faces"]))

    def test_procedural_extras_curl_noise_thickness_twist_and_mask_affects_only(self):
        spine = [(0.0, -0.12, 0.12 - 0.28 * i / 19.0) for i in range(20)]
        curled, sc_c, _tw = hprof.apply_extras_to_spine(
            spine, [{"kind": "CURL", "turns": 2.5, "radius": 0.020, "start_v": 0.2, "thin_crowded": True}],
        )
        max_disp = max(hmath.v_dist(a, b) for a, b in zip(spine, curled))
        self.assertGreater(max_disp, 0.012)
        self.assertLess(min(sc_c), 0.95)  # thin_crowded active on tight turns!
        self.assertAlmostEqual(hmath.v_dist(spine[0], curled[0]), 0.0, places=6)  # root stays anchored!

        # Mask with affects_only=['CURL'] must silence curl while letting NOISE still displace!
        masked, _s2, _t2 = hprof.apply_extras_to_spine(spine, [
            {"kind": "MASK", "weights": [[0.0, 1.0], [1.0, 1.0]], "affects_only": ["CURL"]},
            {"kind": "CURL", "turns": 2.5, "radius": 0.020, "start_v": 0.0},
            {"kind": "NOISE", "amplitude": 0.014, "frequency": 3.0, "start_v": 0.1},
        ])
        only_noise, _s3, _t3 = hprof.apply_extras_to_spine(spine, [
            {"kind": "NOISE", "amplitude": 0.014, "frequency": 3.0, "start_v": 0.1},
        ])
        self.assertLess(max(hmath.v_dist(a, b) for a, b in zip(masked, only_noise)), 1e-6)

    def test_y_branch_watertight_manifold_standard_and_compact(self):
        spine = [(0.01 * math.sin(i * 0.2), -0.11, 0.10 - 0.24 * i / 13.0) for i in range(14)]
        for compact in (False, True):
            y_mesh = hbranch.build_y_branch_lock(
                spine, width=0.046, thickness=0.016, split_v=0.55, spread=0.030, compact=compact,
            )
            self.assertTrue(_is_closed_manifold(y_mesh["faces"]), f"compact={compact}")
            self.assertGreater(_min_poly_area(y_mesh["verts"], y_mesh["faces"]), 1e-10)
            # Two distinct spread razor tips at the end of verts list.
            tip_sep = hmath.v_dist(y_mesh["verts"][-2], y_mesh["verts"][-1])
            self.assertGreater(tip_sep, 0.045)

    def test_scissors_merge_trunks_crown_brush_optimize_and_loop_guides(self):
        c_a = [(-0.04, -0.11, 0.10 - 0.22 * i / 13.0) for i in range(14)]
        c_b = [(0.04, -0.11, 0.10 - 0.22 * i / 13.0) for i in range(14)]
        upper, lower = hbranch.cut_polyline_at_t(c_a, 0.5)
        self.assertAlmostEqual(upper[-1][2], lower[0][2], places=5)
        self.assertGreater(upper[0][2], upper[-1][2])
        p_up, p_lo = hbranch.cut_polyline_by_plane(c_a, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0))
        self.assertIsNotNone(p_up)
        self.assertAlmostEqual(p_up[-1][2], 0.0, places=4)

        wall = _two_curve_grid(n_v=10)
        left_c, right_c = hbranch.split_wall_grid(wall["verts"], wall["n_u"], wall["n_v"], 0.45)
        self.assertEqual(len(left_c), 3)
        self.assertEqual(len(right_c), 3)
        self.assertAlmostEqual(hmath.v_dist(left_c[-1][5], right_c[0][5]), 0.0, places=6)

        za, zb = hbranch.merge_wall_trunks([c_a], [c_b], merge_v=0.40, samples_v=14)
        self.assertLess(hmath.v_dist(za[0][0], zb[0][0]), 1e-5)
        self.assertGreater(hmath.v_dist(za[0][-1], zb[0][-1]), 0.07)

        for style in hbranch.PARTING_STYLES:
            part = hbranch.generate_parting_line((0.0, 0.0, 1.5), (0.10, 0.11, 0.12), style=style)
            self.assertEqual(len(part), 10)
        snapped = hbranch.snap_curve_root_to_parting(
            [(0.04, 0.0, 1.58), (0.06, 0.0, 1.48), (0.07, 0.0, 1.38)],
            hbranch.generate_parting_line((0.0, 0.0, 1.5), (0.10, 0.11, 0.12), style="CENTER"),
            ref_center=(0.0, 0.0, 1.5),
        )
        self.assertLess(abs(snapped[0][0]), 0.005)

        avg = hbranch.average_polylines([c_a, c_b], samples_v=12)
        self.assertAlmostEqual(avg[6][0], 0.0, places=5)
        opt = hbranch.optimize_polyline_anchors(c_a, tolerance=0.003)
        self.assertEqual(len(opt), 2)  # Straight line collapses to endpoints!
        inflated = hbranch.sculpt_polyline_brush(c_a, c_a[6], 0.10, mode="INFLATE", strength=0.8, ref_center=(0.0, 0.0, 0.0))
        self.assertGreater(hmath.v_len(inflated[6]), hmath.v_len(c_a[6]))

        aligned = hbranch.resample_with_loop_guides(c_a, [0.02, -0.05], samples_v=14)
        self.assertTrue(any(abs(p[2] - 0.02) < 1e-4 for p in aligned))
        self.assertTrue(any(abs(p[2] - (-0.05)) < 1e-4 for p in aligned))

        mirrored = hprof.mirror_curves_x([c_a, c_b], center_x=0.0)
        self.assertAlmostEqual(mirrored[0][0][0], -0.04, places=5)  # Reversed U + negated X!

    def test_artist_schemas_and_hair_card_sculpt_disclosure(self):
        op = validate_operation({
            "kind": "stylized_hair_wall",
            "target": None,
            "parameters": {
                "curves": [CURVE_A],
                "live": True,
                "mirror_x": True,
                "custom_profile": "star",
                "curl_turns": 2.0,
                "noise_amplitude": 0.008,
                "split_end_v": 0.58,
                "loop_guide_zs": [0.05, -0.02],
            },
        })
        p = op["parameters"]
        self.assertEqual(p["custom_profile"], "STAR")
        self.assertTrue(p["live"] and p["mirror_x"])

        class _Src:
            def snapshot(self):
                return hair_card.Snapshot(
                    names=("Wall", "C1", "C2"), curve_count=2, mesh_count=1, wall_count=2,
                    live_wall=True, mirror_on=True, total_tris=1420, inspect_mode="TOPOLOGY",
                )
        card = hair_card.HairCard(_Src())
        ui = card_kit.UiState()
        plan_closed = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertLessEqual(plan_closed.card[3], 640.0)   # Kit rhythm (4.1.0).

        card.sculpt_open = True
        plan_sculpt = card.layout(VIEW, 1280, 900, 1.0, ui)
        acts = plan_sculpt.hit_actions()
        # Live 2D profile GPU thumbnail painter must be queued as a ("paint", ...) op!
        self.assertTrue(any(op[0] == "paint" for op in plan_sculpt.ops))
        for expected in (
            "edit_profile", "curve_brush", "relax_mesh", "snap_surface",
            "toggle_live", "mirror_hair", "scissors_split", "branch_split", "merge_trunks",
            "fill_gap", "add_curl", "add_noise", "clear_extras",
            "smooth_guides", "optimize_guides", "edges_to_curves",
        ):
            self.assertIn(expected, acts)

        card.sculpt_open = False
        card.panels_open = True
        plan_panels = card.layout(VIEW, 1280, 900, 1.0, ui)
        p_acts = plan_panels.hit_actions()
        for expected in ("add_panel", "make_braid", "parting_style", "crown_parting", "attach_parting",
                         "inspect_mode", "crown_normals", "hair_outline", "projection_mode"):
            self.assertIn(expected, p_acts)

    def test_mesh_brush_island_auto_mask_curve_brush_relax_and_grab(self):
        # Two disconnected vertical 4-vertex strand ribbons side by side (1 cm apart!).
        world = {}
        adj = {}
        normals = {}
        for island, x0 in ((0, -0.006), (1, 0.006)):
            base = island * 12
            for row in range(6):
                z = 0.12 - 0.04 * row
                i_l, i_r = base + row * 2, base + row * 2 + 1
                world[i_l] = (x0 - 0.004, -0.10, z)
                world[i_r] = (x0 + 0.004, -0.10, z)
                normals[i_l] = normals[i_r] = (0.0, -1.0, 0.0)
                adj.setdefault(i_l, []).append(i_r)
                adj.setdefault(i_r, []).append(i_l)
                if row > 0:
                    p_l, p_r = base + (row - 1) * 2, base + (row - 1) * 2 + 1
                    adj[i_l].append(p_l); adj[p_l].append(i_l)
                    adj[i_r].append(p_r); adj[p_r].append(i_r)

        iso0 = mbrush.connected_island_indices(adj, [0])
        self.assertEqual(iso0, set(range(12)))
        self.assertTrue(iso0.isdisjoint(set(range(12, 24))))

        # Curve Brush sweeps island 0 tip strongly to -X; island 1 must not be in updates!
        stroke = [(-0.006, -0.10, 0.12), (-0.014, -0.10, 0.04), (-0.048, -0.10, -0.08)]
        upd = mbrush.deform_points_along_curve(world, iso0, stroke, strength=1.0, preserve_root_frac=0.20, radius=0.10)
        self.assertTrue(all(i in iso0 for i in upd))
        self.assertNotIn(0, upd)  # Root stays anchored!
        tip_l, tip_r = upd[10], upd[11]
        self.assertLess(0.5 * (tip_l[0] + tip_r[0]), -0.032)  # Tip followed stroke!
        # Cross-section width at tip is preserved (never collapsed flat!).
        self.assertGreater(hmath.v_dist(tip_l, tip_r), 0.005)

        # Tangential Relax smooths a perturbed vertex along surface while keeping Y normal depth intact!
        world_p = dict(world)
        world_p[4] = (-0.014, -0.10, 0.065)
        relaxed = mbrush.relax_points_tangential(world_p, normals, adj, iso0, world_p[4], 0.06, strength=0.8, iterations=2)
        self.assertAlmostEqual(relaxed[4][1], -0.10, places=5)
        self.assertNotAlmostEqual(relaxed[4][0], world_p[4][0], places=4)

        # Shape-Preserving Grab moves within radius and ignores vertices outside radius!
        grabbed = mbrush.grab_points_shape_preserving(world, iso0, world[10], 0.04, (0.02, 0.0, 0.0), strength=1.0)
        self.assertIn(10, grabbed)
        self.assertGreater(grabbed[10][0], world[10][0] + 0.015)
        self.assertNotIn(0, grabbed)

    def test_profile_editor_state_3stage_snap_clipboard_and_layout(self):
        rect = (100.0, 100.0, 280.0, 200.0)
        st = prof_ed.ProfileEditorState(root="DIAMOND")
        self.assertEqual(st.active_stage, "ROOT")
        # Roundtrip coordinate mapping
        p0 = st.active_points()[0]
        cx, cy = prof_ed.profile_to_canvas(p0, rect)
        rx, ry = prof_ed.canvas_to_profile(cx, cy, rect)
        self.assertAlmostEqual(rx, p0[0], places=4)
        self.assertAlmostEqual(ry, p0[1], places=4)
        self.assertEqual(st.pick_vertex(cx + 2.0, cy - 2.0, rect), 0)

        # Drag with Shift snap (0.05 step), insert point, delete point (and >=3 guard)
        target_x, target_y = prof_ed.profile_to_canvas((0.33, 0.87), rect)
        snapped = st.drag_vertex(0, target_x, target_y, rect, snap=True)
        self.assertAlmostEqual(snapped[0], 0.35, places=4)
        n_before = len(st.active_points())
        self.assertEqual(st.insert_at_canvas(cx + 15.0, cy + 15.0, rect), n_before + 1)
        self.assertTrue(st.delete_vertex(0))
        st.apply_preset("TRIANGLE")
        self.assertEqual(len(st.active_points()), 3)
        self.assertFalse(st.delete_vertex(0))  # >= 3 vertex guard!

        # 3-stage morph & Copy/Paste clipboard
        st.set_stage("MID"); st.apply_preset("STAR")
        st.set_stage("TIP"); st.apply_preset("OVAL")
        self.assertTrue(st.copy_to_clipboard())
        st2 = prof_ed.ProfileEditorState(root="DIAMOND")
        self.assertTrue(st2.paste_from_clipboard())
        self.assertEqual(len(st2.stages["ROOT"]), 3)
        self.assertEqual(len(st2.stages["MID"]), len(st.stages["MID"]))
        self.assertEqual(len(st2.stages["TIP"]), len(st.stages["TIP"]))

        ly = prof_ed._editor_layout(1280, 900, 1.0)
        self.assertEqual(set(ly["tabs"].keys()), {"ROOT", "MID", "TIP"})
        self.assertEqual(len(ly["presets"]), 9)
        self.assertEqual(set(ly["footer"].keys()), {"COPY", "PASTE", "CANCEL", "APPLY"})

    def test_paint_mask_contour_extraction_color_segmentation_and_broad_root_rails(self):
        # Paint a synthetic 128x128 S-curved anime hair lock with broad top root (26 px wide) and sharp hooked tip!
        w, h = 128, 128
        rgb = [[(240, 240, 240)] * w for _ in range(h)]
        target_rgb = (220, 40, 140)
        for y in range(16, 112):
            t = (y - 16) / 95.0
            cx = 64.0 - 16.0 * math.sin(math.pi * t) + 12.0 * (t * t)
            half_w = 13.0 * (1.0 - t * t) + 0.6
            for x in range(w):
                if abs(x - cx) <= half_w:
                    rgb[y][x] = target_rgb
        # Add a distracting second island in another color (and a tiny speck in same color) to verify isolation!
        rgb[5][5] = target_rgb
        for y in range(20, 60):
            for x in range(10, 22):
                rgb[y][x] = (30, 180, 220)

        mask = mtrace.segment_color_region(rgb, target_rgb, tol=25.0, seed_px=(64, 30))
        contour = mtrace.extract_contour_from_mask(mask, smooth_passes=2)
        self.assertGreater(len(contour), 20)
        split = mtrace.split_contour_into_rails(contour, samples=24)
        left_px, right_px = split["left_px"], split["right_px"]
        self.assertEqual(len(left_px), 24)
        self.assertEqual(len(right_px), 24)
        # Broad non-pinched root preserved (>= 14 px wide at top)!
        root_sep = math.hypot(right_px[0][0] - left_px[0][0], right_px[0][1] - left_px[0][1])
        self.assertGreater(root_sep, 14.0)
        # Tip converges sharply near bottom (y ~ 111)!
        self.assertGreater(split["tip_px"][1], 106.0)
        err = mtrace.contour_error_px(left_px, right_px, left_px, right_px)
        self.assertAlmostEqual(err["max_px"], 0.0, places=4)

        # Multi-island non-overlapping layer sheet extraction (3 separated locks left-to-right!)
        sheet = [[False] * 180 for _ in range(120)]
        for cx in (32, 90, 148):
            for y in range(18, 102):
                t = (y - 18) / 83.0
                hw = 10.0 * (1.0 - 0.85 * t * t) + 1.0
                for x in range(180):
                    if abs(x - cx) <= hw:
                        sheet[y][x] = True
        islands = mtrace.extract_all_layer_islands(sheet, min_area_px=30, samples=16)
        self.assertEqual(len(islands), 3)
        self.assertLess(islands[0]["centroid_px"][0], islands[1]["centroid_px"][0])
        self.assertLess(islands[1]["centroid_px"][0], islands[2]["centroid_px"][0])

        # Flush root taper: thin flush root thickness at v=0 while retaining broad root width!
        wall = _two_curve_grid(n_v=12)
        fl = hlock.extrude_wall_enhanced(
            wall["verts"], wall["n_u"], wall["n_v"], thickness=0.016,
            profile="DIAMOND", tip_collapse=True, compact_profile=True,
            preserve_drawn_width=True, flush_root_taper=True,
        )
        self.assertTrue(_is_closed_manifold(fl["faces"]))
        n_u = fl["n_u"]
        body_v = fl["n_v"] - 1
        n_grid = body_v * n_u
        root_th = hmath.v_dist(fl["verts"][n_u // 2], fl["verts"][n_grid + n_u // 2])
        mid_th = hmath.v_dist(fl["verts"][5 * n_u + n_u // 2], fl["verts"][n_grid + 5 * n_u + n_u // 2])
        self.assertLess(root_th, 0.35 * mid_th)  # Flush root entry!
        root_w = hmath.v_dist(fl["verts"][0], fl["verts"][n_u - 1])
        self.assertGreater(root_w, 0.035)  # Broad non-pinched root width preserved!

    def test_declarative_hair_spec_validation_stroke_rails_and_anti_slab_guard(self):
        l_px, r_px, c_px = hrunner.stroke_to_rails_2d(
            [[256, 90], [244, 180], [238, 280], [250, 340]],
            [22, 18, 10, 0],
            samples=16,
        )
        self.assertEqual(len(l_px), 16)
        self.assertEqual(len(r_px), 16)
        self.assertEqual(len(c_px), 16)
        st = hrunner.lock_px_width_stats(l_px, r_px)
        self.assertAlmostEqual(st["max_px"], 22.0, delta=1.5)
        self.assertLess(math.hypot(l_px[-1][0] - r_px[-1][0], l_px[-1][1] - r_px[-1][1]), 1e-4)

        ok_spec = {
            "head_object": "Face | Matsuri",
            "cameras": {"000": "000 | Front"},
            "layers": [{
                "name": "L5_OuterBase",
                "profile": "DIAMOND",
                "max_width_px": 32.0,
                "locks": [{
                    "id": "L5_F01",
                    "view": "000",
                    "center_px": [[256, 90], [248, 220], [252, 320]],
                    "widths_px": [24, 18, 2],
                }],
            }],
        }
        summary = hrunner.validate_hair_spec(ok_spec)
        self.assertEqual(summary, {"layers": 1, "locks": 1})

        # Anti-slab guard MUST refuse giant fat clay slabs exceeding layer max_width_px!
        slab_spec = {
            "head_object": "Face | Matsuri",
            "cameras": {"000": "000 | Front"},
            "layers": [{
                "name": "L5_OuterBase",
                "max_width_px": 32.0,
                "locks": [{
                    "id": "L5_SLAB",
                    "view": "000",
                    "center_px": [[256, 90], [256, 320]],
                    "widths_px": [64, 58, 4],
                }],
            }],
        }
        with self.assertRaises(RefusalError):
            hrunner.validate_hair_spec(slab_spec)

        # Invalid parting style & out-of-range part_t_range must refuse cleanly!
        with self.assertRaises(RefusalError):
            hrunner.validate_hair_spec(dict(ok_spec, parting={"style": "INVALID_STYLE"}))
        bad_tr = dict(ok_spec, layers=[{
            "name": "L5", "max_width_px": 32.0,
            "locks": [{"id": "L5_BAD_T", "view": "000", "center_px": [[256, 90], [256, 220]], "widths_px": [18, 2], "part_t_range": [-0.2, 1.4]}],
        }])
        with self.assertRaises(RefusalError):
            hrunner.validate_hair_spec(bad_tr)
        # Valid parting + hairline + whorl anchors pass cleanly!
        good_part = dict(ok_spec, parting={"style": "PARTING_AND_WHORL", "line_xyz": [[0, -0.02, 0.22], [0, 0.03, 0.22]]}, layers=[{
            "name": "L5", "max_width_px": 32.0,
            "locks": [
                {"id": "L5_P", "view": "000", "center_px": [[256, 90], [248, 220]], "widths_px": [18, 2], "root_anchor": "parting", "part_t_range": [0.1, 0.4]},
                {"id": "L5_W", "view": "000", "center_px": [[256, 90], [260, 220]], "widths_px": [18, 2], "root_anchor": "whorl", "whorl_angle_range": [-25, 25]},
                {"id": "L2_H", "view": "000", "center_px": [[256, 380], [240, 410]], "widths_px": [16, 2], "root_anchor": "hairline"},
            ],
        }])
        self.assertEqual(hrunner.validate_hair_spec(good_part)["locks"], 3)

        # Invalid profile must refuse cleanly!
        bad_prof = dict(ok_spec, layers=[{"name": "L5", "profile": "BOGUS", "locks": []}])
        with self.assertRaises(RefusalError):
            hrunner.validate_hair_spec(bad_prof)

        # Curvature-safe 180-deg tight C-curl stroke: inner rail must never self-fold or exceed max width!
        c_pts = [[250, 120], [264, 170], [268, 220], [258, 260], [238, 272], [220, 258]]
        cl, cr, cc = hrunner.stroke_to_rails_2d(c_pts, [24, 24, 24, 22, 16, 0], samples=24)
        c_stats = hrunner.lock_px_width_stats(cl, cr)
        self.assertLessEqual(c_stats["max_px"], 25.0)
        pf = hrunner.preflight_spec_widths({
            "layers": [{
                "name": "L4_Mid3", "max_width_px": 26.0,
                "locks": [{"id": "L4_C1", "view": "000", "center_px": c_pts, "widths_px": [24, 24, 24, 22, 16, 0]}],
            }],
        })
        self.assertEqual(pf["L4_Mid3"]["violations"], [])
        self.assertLessEqual(pf["L4_Mid3"]["worst_px"], 25.0)

        # Stylized Hair Spec scene-program operation validation & anti-slab enforcement!
        import json
        spec_op = validate_operation({
            "kind": "stylized_hair_spec",
            "target": None,
            "parameters": {
                "head_object": HEAD_PTR,
                "anatomy_colliders": [EAR_PTR],
                "cameras": [CURVE_A],
                "camera_views": ["000"],
                "spec_json": json.dumps({
                    "layers": [{
                        "name": "L5_OuterBase", "max_width_px": 32.0,
                        "locks": [{"id": "L5_F01", "view": "000", "center_px": [[256, 90], [250, 250]], "widths_px": [22, 2]}],
                    }],
                }),
                "name": "HeroHairSpec",
                "alias": "hspec",
            },
        })
        self.assertEqual(affected_references(spec_op), (HEAD_PTR, EAR_PTR, CURVE_A))
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "stylized_hair_spec",
                "target": None,
                "parameters": {
                    "head_object": HEAD_PTR,
                    "cameras": [CURVE_A],
                    "camera_views": ["000"],
                    "spec_json": json.dumps({
                        "layers": [{
                            "name": "L5_OuterBase", "max_width_px": 30.0,
                            "locks": [{"id": "L5_FAT", "view": "000", "center_px": [[256, 90], [256, 280]], "widths_px": [72, 4]}],
                        }],
                    }),
                },
            })

    def test_reference_model_selection_prefers_25_sunburst_with_explicit_fallbacks(self):
        # 1. OpenAI available -> standardize on gpt-image-2.5-sunburst!
        r1 = hrefs.select_hair_reference_model([
            {"id": "gem1", "mode": "gemini_images_api", "models": ["gemini-3-pro-image"]},
            {"id": "oai1", "mode": "openai_images_api", "models": ["gpt-image-2.6-sunburst", "gpt-image-2.5-sunburst"]},
        ])
        self.assertEqual(r1["service"], "openai_images_api")
        self.assertEqual(r1["model"], "gpt-image-2.5-sunburst")
        self.assertTrue(r1["is_primary_standard"])

        # 2. No OpenAI, fal Sunburst available -> pick fal Sunburst fallback cleanly!
        r2 = hrefs.select_hair_reference_model([
            {"id": "fal1", "mode": "fal_api", "models": ["fal-ai/gpt-image-2.5-sunburst/edit", "seedream-5.5"]},
            {"id": "gem1", "mode": "gemini_images_api", "models": ["gemini-3-pro-image"]},
        ])
        self.assertEqual(r2["service"], "fal_api")
        self.assertIn("sunburst", r2["model"])
        self.assertFalse(r2["is_primary_standard"])

        # 3. Only Gemini available -> pick gemini-3-pro-image!
        r3 = hrefs.select_hair_reference_model([
            {"id": "gem1", "mode": "gemini_images_api", "models": ["gemini-3.1-flash-image", "gemini-3-pro-image"]},
        ])
        self.assertEqual(r3["service"], "gemini_images_api")
        self.assertEqual(r3["model"], "gemini-3-pro-image")
        self.assertFalse(r3["is_primary_standard"])

        # 4. Neither OpenAI nor Gemini -> Seedream fallback, else None!
        r4 = hrefs.select_hair_reference_model([{"id": "fal1", "mode": "fal_api", "models": ["seedream-5.0-pro"]}])
        self.assertEqual(r4["service"], "fal_api")
        self.assertEqual(r4["model"], "seedream-5.0-pro")
        self.assertIsNone(hrefs.select_hair_reference_model([]))

        p1 = hrefs.build_hair_layer_sheet1_prompt("Matsuri", "chestnut bob with right-swept bangs")
        p2 = hrefs.build_hair_layer_sheet2_prompt("Matsuri")
        self.assertIn("`Scalp`: Strictly a tight, smooth, hairline-fitted scalp cap", p1)
        self.assertIn("BANGS-FREE concentric bob volume shell", p1)
        self.assertIn("CONTINUOUSLY FROM A SMOOTH BROAD CROWN/PARTING ROOT", p2)
        self.assertNotIn("symmetrical", p1.lower())
        self.assertNotIn("symmetrical", p2.lower())
        self.assertIn("never mirror", p1.lower())
        self.assertIn("never mirror", p2.lower())

        # Anti-mirroring audit flags exact (img_w - x) mirror pairs cleanly!
        mir = hrefs.audit_left_right_mirroring({
            "img_w": 512,
            "layers": [{"name": "L5", "locks": [
                {"id": "W_L", "view": "000", "center_px": [[240, 45], [440, 260], [410, 380]]},
                {"id": "W_R", "view": "000", "center_px": [[272, 45], [72, 260], [102, 380]]},
                {"id": "B_1", "view": "000", "center_px": [[280, 42], [230, 180], [180, 260]]},
            ]}],
        })
        self.assertEqual(mir["mirrored_pair_count"], 1)
        self.assertAlmostEqual(mir["mirrored_lock_pct"], 66.7, places=1)

    def test_full_review_suite_no_quick_skip_and_silhouette_diff_tile(self):
        import numpy as np
        import pathlib

        # Required review sheets must always include exploded cumulative + isolated + crown + diff + individual locks.
        for req in (
            "five_view_comparison.png",
            "crown_parting_closeup.png",
            "exploded_6_layers_assembly.png",
            "exploded_6_layers_isolated.png",
            "isolated_vs_sheet2_side_by_side.png",
            "isolated_diff_6layer.png",
            "silhouette_diff_4view.png",
            "individual_locks_both_sides.png",
        ):
            self.assertIn(req, hrefs.SPEC_REVIEW_REQUIRED_SHEETS)

        # Signed diff tile must report overlap, missing_pct, and excess_pct accurately!
        ren = np.zeros((128, 128), dtype=np.float32)
        ref = np.zeros((128, 128), dtype=bool)
        ref[20:100, 20:100] = True      # 80x80 = 6400 ref px
        ren[20:100, 20:80] = 1.0        # 80x60 = 4800 overlap px (1600 missing = 25%)
        ren[20:40, 100:120] = 1.0       # 20x20 = 400 excess px (6.25% excess)
        tile, stats = hrefs.compose_silhouette_diff_tile(ren, ref, grid_step_px=64)
        self.assertEqual(tile.shape, (128, 128, 4))
        self.assertAlmostEqual(stats["missing_pct"], 25.0, places=2)
        self.assertAlmostEqual(stats["excess_pct"], 6.25, places=2)
        self.assertAlmostEqual(stats["iou"], 4800 / 6800.0, places=3)
        # Pixel checks away from 64px grid line: overlap=green, missing=red, excess=cyan
        self.assertGreater(tile[30, 30, 1], tile[30, 30, 0])
        self.assertGreater(tile[30, 90, 0], tile[30, 90, 1])
        self.assertGreater(tile[30, 110, 2], tile[30, 110, 0])

        # Verify hair_sculpt_spec_review.py no longer gates exploded sheets behind `if mode == 'full':`
        # and uses bare-head holdout occlusion during isolated per-layer renders!
        review_src = (pathlib.Path(hrefs.__file__).parent / "hair_sculpt_spec_review.py").read_text(encoding="utf-8")
        self.assertNotIn("if mode == 'full':", review_src)
        self.assertIn("silhouette_diff_4view.png", review_src)
        self.assertIn("bare-head holdout occlusion", review_src)
        self.assertLessEqual(len(review_src.splitlines()), 500)
        rules = hrefs.build_spec_iteration_rules()
        self.assertTrue(any("no stripped quick mode" in r for r in rules))
        self.assertTrue(any("exploded 6-layer reference" in r for r in rules))

    def test_fix3_tip_density_bias_and_3d_helical_belly_curl(self):
        import pathlib

        # 1. Non-uniform tip_density_bias packs more rings into the lower curled 35% with zero extra tris!
        line = [(100.0, 0.0), (100.0, 100.0), (100.0, 200.0)]
        unif = mtrace.resample_polyline_2d(line, 15, tip_bias=0.0)
        biased = mtrace.resample_polyline_2d(line, 15, tip_bias=0.55)
        self.assertEqual(len(biased), len(unif))
        self.assertAlmostEqual(biased[0][1], 0.0, places=4)
        self.assertAlmostEqual(biased[-1][1], 200.0, places=4)
        in_tip_unif = sum(1 for p in unif if p[1] >= 130.0)
        in_tip_bias = sum(1 for p in biased if p[1] >= 130.0)
        self.assertGreater(in_tip_bias, in_tip_unif + 1)

        # Width profile stays anchored to physical arc length under tip_bias!
        lp, rp, cp = hrunner.stroke_to_rails_2d(line, [20.0, 20.0, 2.0], samples=15, tip_bias=0.55)
        self.assertEqual(len(lp), 15)
        self.assertEqual(len(rp), 15)
        # Preserve non-uniform v spacing through build_quad_wall_data
        c_l = [(p[0] * 0.001, -0.05, -p[1] * 0.001) for p in lp]
        c_r = [(p[0] * 0.001, -0.05, -p[1] * 0.001) for p in rp]
        wall = hmath.build_quad_wall_data([c_l, c_r], samples_v=15, preserve_v_spacing=True)
        zs = [wall["verts"][iv * 2][2] for iv in range(15)]
        self.assertAlmostEqual(zs[7], -cp[7][1] * 0.001, places=5)

        # 2. 3D helical curl roll (+180 deg outward-up, -180 deg inward-up) + plump belly + twist!
        # Straight vertical ribbon along +X side of head center (0, 0, 0), flowing downward (-Z)
        rings = []
        for iv in range(16):
            z = 0.10 - 0.02 * iv
            if iv == 15:
                rings.append([(0.10, 0.0, z)])  # welded razor tip
            else:
                rings.append([(0.102, -0.01, z), (0.102, 0.01, z), (0.098, -0.01, z), (0.098, 0.01, z)])
        out_flip = hlock.apply_tip_curl_to_ring_points(
            rings, (0.0, 0.0, 0.0), start_v=0.60, curl_roll_deg=180.0, curl_belly_scale=1.35,
        )
        in_curl = hlock.apply_tip_curl_to_ring_points(
            rings, (0.0, 0.0, 0.0), start_v=0.60, curl_roll_deg=-180.0, curl_twist_deg=90.0,
        )
        # Stem rings above start_v stay completely unchanged!
        self.assertEqual(out_flip[0], rings[0])
        self.assertEqual(out_flip[4], rings[4])
        # Outward +180 flip swings outward (+X > 0.115) in mid-curl and curls back upward at tip!
        mid_x_out = max(sum(p[0] for p in r) / len(r) for r in out_flip[9:])
        self.assertGreater(mid_x_out, 0.115)
        self.assertGreater(out_flip[-1][0][2], rings[-1][0][2] + 0.04)
        # Inward -180 curl swings inward (-X < 0.085) under chin!
        min_x_in = min(sum(p[0] for p in r) / len(r) for r in in_curl[9:])
        self.assertLess(min_x_in, 0.085)
        # Belly scale swells mid-curl ribbon width (~1.35x) while preserving welded razor tip!
        w_orig = hmath.v_dist(rings[12][0], rings[12][1])
        w_belly = hmath.v_dist(out_flip[12][0], out_flip[12][1])
        self.assertGreater(w_belly, w_orig * 1.20)
        self.assertEqual(len(out_flip[-1]), 1)

        # 3. Enforce <= 500 lines across every hair_sculpt_*.py module!
        addon_dir = pathlib.Path(hrefs.__file__).parent
        for py in sorted(addon_dir.glob("hair_sculpt_*.py")):
            self.assertLessEqual(len(py.read_text(encoding="utf-8").splitlines()), 500, msg=f"{py.name} > 500 lines")

        # 4. Hard gate evaluator + Two-Stage Workflow rules!
        clean_audit = {
            "bare_head_intact": True, "bare_head_preserved": "53/53",
            "anatomy_intersecting_locks": 0, "anatomy_intersecting_names": [],
            "total_tris": 14960, "native": {"boundary_edges": 0, "uv_degenerate_faces": 0},
            "root_hygiene": {
                "floating_root_locks": 0, "pinched_root_locks": 0,
                "protruding_root_tabs": 0, "sharp_takeoff_kinks": 0,
                "max_root_gap_mm": 0.4, "pole_pileup_count": 6,
            },
            "mirror_audit": {"mirrored_pair_count": 0, "sample_pairs": []},
        }
        self.assertTrue(hrefs.evaluate_spec_hard_gates(clean_audit)["passed"])
        bad_audit = dict(clean_audit, anatomy_intersecting_locks=1, anatomy_intersecting_names=["Fringe_brow_return"],
                         mirror_audit={"mirrored_pair_count": 1, "sample_pairs": [("A", "B")]})
        res_bad = hrefs.evaluate_spec_hard_gates(bad_audit)
        self.assertFalse(res_bad["passed"])
        self.assertEqual(len(res_bad["failures"]), 2)
        self.assertTrue(any("Two-Stage Authoring Workflow" in r for r in hrefs.build_spec_iteration_rules()))
        self.assertTrue(any("hard_gates.passed" in r for r in hrefs.build_spec_iteration_rules()))

        # 5. Pure-NumPy JFA 2D SDF + organic strand fluting math (Upgrade A)!
        import numpy as np
        from angelo_agent import hair_sculpt_spec_shell_math as smath
        mask = np.zeros((64, 64), dtype=bool)
        mask[16:48, 20:44] = True
        sdf, nx, ny = smath.mask_sdf_jfa_2d(mask)
        self.assertEqual(sdf.shape, (64, 64))
        self.assertLess(sdf[32, 32], -10.0)
        self.assertAlmostEqual(float(sdf[32, 10]), 10.0, places=1)
        self.assertEqual(int(nx[32, 10]), 20)
        self.assertAlmostEqual(float(sdf[32, 43]), 0.0, places=2)
        self.assertTrue(-1.05 <= smath.flute_wave(1.23, 20.0) <= 1.05)

        # 6. Elliptical 4-view visual-hull clamp preserves cardinals, rounds 45-deg corners, guards open rear shells!
        box_ring = [(0.10, 0.0), (-0.10, 0.0), (0.0, 0.12), (0.0, -0.11), (0.10, 0.12), (-0.10, -0.11)]
        clamped = smath.clamp_elliptical_visual_hull_xy(box_ring, (0.0, 0.0), max_rho=1.03)
        self.assertAlmostEqual(float(clamped[0, 0]), 0.10, places=6)
        self.assertAlmostEqual(float(clamped[2, 1]), 0.12, places=6)
        self.assertLess(math.hypot(float(clamped[4, 0]) / 0.10, float(clamped[4, 1]) / 0.12), 1.035)
        rear_open = [(0.10, 0.01), (0.08, 0.11), (0.0, 0.12), (-0.08, 0.11), (-0.10, -0.005)]
        clamped_rear = smath.clamp_elliptical_visual_hull_xy(rear_open, (0.0, 0.0), max_rho=1.03)
        self.assertGreater(abs(float(clamped_rear[4, 0])), 0.095)


if __name__ == "__main__":
    unittest.main()
