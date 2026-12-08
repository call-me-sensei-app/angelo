# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo's native skinned-mesh finger-to-prop collision & grab engine.

Pure NumPy / Python (no Blender):
- Exact signed distance on sharp 90-degree cubes, closed cylinders, spheres and thin open shells
  (verifying Baerentzen & Aanaes angle-weighted pseudo-normals eliminate edge/corner sign flips).
- Articulated 5-digit skinned hand grab tests: WRAP (POWER / AUTO / SURFACE / PINCH), RESOLVE,
  RELEASE, finger-to-finger self-collision separation and warm-started temporal stability.
- Closed schema, canonical validation, dependency tracking and RIG tool contract checks.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import math
import sys
import unittest
from pathlib import Path

from host_test_policy import required_skip

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import numpy as np
    import hand_fixtures as F
    from angelo_agent import (
        action_catalog, derived_checks, hand_grab_spec, hand_prop_contact as P,
        hand_prop_digits as D, hand_prop_pose as HP, hand_rig as H, hand_skin as S,
    )
    from angelo_agent.hand_math import Budget, HandError
    from angelo_agent.hand_pose import Solver
    from angelo_agent.plan_kinds import DEFERRED_ACTIONS, DEFERRED_TOOLS
    from angelo_agent.tool_specs import TOOL_MAP, validate_call
except ImportError:
    np = F = action_catalog = derived_checks = hand_grab_spec = P = D = HP = H = S = None
    Budget = HandError = Solver = None
    DEFERRED_ACTIONS = DEFERRED_TOOLS = TOOL_MAP = validate_call = None

ARM_HANDLE = "scn:" + "a" * 32 + ":10"
MESH_HANDLE = "scn:" + "a" * 32 + ":11"
PROP_HANDLE = "scn:" + "a" * 32 + ":12"
PROP2_HANDLE = "scn:" + "a" * 32 + ":13"


def _make_box(center, half_extents):
    """Watertight triangulated axis-aligned box with outward-pointing winding."""
    cx, cy, cz = center
    hx, hy, hz = half_extents
    verts = np.array([
        [cx - hx, cy - hy, cz - hz], [cx + hx, cy - hy, cz - hz],
        [cx + hx, cy + hy, cz - hz], [cx - hx, cy + hy, cz - hz],
        [cx - hx, cy - hy, cz + hz], [cx + hx, cy - hy, cz + hz],
        [cx + hx, cy + hy, cz + hz], [cx - hx, cy + hy, cz + hz],
    ], dtype=np.float64)
    tris = np.array([
        [0, 2, 1], [0, 3, 2],  # -Z
        [4, 5, 6], [4, 6, 7],  # +Z
        [0, 1, 5], [0, 5, 4],  # -Y
        [2, 3, 7], [2, 7, 6],  # +Y
        [0, 4, 7], [0, 7, 3],  # -X
        [1, 2, 6], [1, 6, 5],  # +X
    ], dtype=np.int64)
    return verts, tris


def _make_cylinder(center, radius, length, axis="Y", segments=24):
    """Watertight triangulated cylinder oriented along ``axis`` ('X', 'Y' or 'Z')."""
    c = np.asarray(center, dtype=np.float64)
    h = 0.5 * length
    angles = np.linspace(0.0, 2.0 * math.pi, segments, endpoint=False)
    cos_a, sin_a = np.cos(angles), np.sin(angles)
    if axis == "Y":
        u_ax, v_ax, w_ax = np.array([1.0, 0, 0]), np.array([0, 0, 1.0]), np.array([0, 1.0, 0])
    elif axis == "X":
        u_ax, v_ax, w_ax = np.array([0, 1.0, 0]), np.array([0, 0, 1.0]), np.array([1.0, 0, 0])
    else:
        u_ax, v_ax, w_ax = np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), np.array([0, 0, 1.0])
    # Ensure right-handed (u x v == w) for outward normals.
    if float(np.cross(u_ax, v_ax) @ w_ax) < 0:
        u_ax, v_ax = v_ax, u_ax
    ring_bot = [c - h * w_ax + radius * (ca * u_ax + sa * v_ax) for ca, sa in zip(cos_a, sin_a)]
    ring_top = [c + h * w_ax + radius * (ca * u_ax + sa * v_ax) for ca, sa in zip(cos_a, sin_a)]
    verts = np.array(ring_bot + ring_top + [c - h * w_ax, c + h * w_ax], dtype=np.float64)
    bot_c, top_c = 2 * segments, 2 * segments + 1
    tris = []
    for i in range(segments):
        j = (i + 1) % segments
        tris.append((i, j, segments + j))
        tris.append((i, segments + j, segments + i))
        tris.append((bot_c, j, i))
        tris.append((top_c, segments + i, segments + j))
    return verts, np.array(tris, dtype=np.int64)


def _make_sphere(center, radius, segs=16, rings=10):
    """Watertight UV sphere with outward normals."""
    c = np.asarray(center, dtype=np.float64)
    verts = [c + np.array([0.0, 0.0, radius])]
    for r_i in range(1, rings):
        phi = math.pi * r_i / rings
        sp, cp = math.sin(phi), math.cos(phi)
        for s_i in range(segs):
            th = 2.0 * math.pi * s_i / segs
            verts.append(c + radius * np.array([sp * math.cos(th), sp * math.sin(th), cp]))
    verts.append(c + np.array([0.0, 0.0, -radius]))
    tris = []
    for s_i in range(segs):
        s2 = (s_i + 1) % segs
        tris.append((0, 1 + s_i, 1 + s2))
    for r_i in range(rings - 2):
        row0 = 1 + r_i * segs
        row1 = row0 + segs
        for s_i in range(segs):
            s2 = (s_i + 1) % segs
            tris.append((row0 + s_i, row1 + s_i, row1 + s2))
            tris.append((row0 + s_i, row1 + s2, row0 + s2))
    south = len(verts) - 1
    last = 1 + (rings - 2) * segs
    for s_i in range(segs):
        s2 = (s_i + 1) % segs
        tris.append((south, last + s2, last + s_i))
    return np.array(verts, dtype=np.float64), np.array(tris, dtype=np.int64)


def _make_open_plane(center, half_w, half_h, normal_axis="+Z"):
    """Open thin rectangular sheet with 2 triangles and 4 boundary edges."""
    cx, cy, cz = center
    if normal_axis == "+Z":
        verts = np.array([
            [cx - half_w, cy - half_h, cz], [cx + half_w, cy - half_h, cz],
            [cx + half_w, cy + half_h, cz], [cx - half_w, cy + half_h, cz],
        ], dtype=np.float64)
    else:
        # +X normal plane (facing left palm when hand is at +X).
        verts = np.array([
            [cx, cy - half_w, cz - half_h], [cx, cy + half_w, cz - half_h],
            [cx, cy + half_w, cz + half_h], [cx, cy - half_w, cz + half_h],
        ], dtype=np.float64)
    tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
    return verts, tris


def _synthetic_hand(**kwargs):
    skel = F.hand_bones(**kwargs).skeleton()
    (hand,) = H.set_palm_normals(H.find_hands(skel))
    hs = S.HandSkin(hand, F.tube_skin(skel, radius=0.0075))
    return skel, hand, hs


def _pose_skeleton(skel, hand, joint_angles_map):
    """Return a new Skeleton whose pose matches ``joint_angles_map`` ({bone_idx: (flex, spread, twist)})."""
    frames = H.joint_frames(hand)
    rels = {j: H.joint_rotation(frames[j], *a) for j, a in joint_angles_map.items()}
    bases = {}
    posed = H.forward_kinematics(skel, hand.bone, rels, bases)
    basis = skel.basis.copy()
    for j, rot in bases.items():
        basis[j][:3, :3] = rot
    return H.Skeleton(skel.names, skel.parents, skel.rest, skel.tails, basis, posed, skel.deform)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class PropSurfaceSignedDistanceTests(unittest.TestCase):
    def test_sharp_cube_exact_signed_distance_at_faces_edges_and_corners(self):
        surf = P.PropSurface([_make_box((0.0, 0.0, 0.0), (1.0, 1.0, 1.0))])
        self.assertFalse(surf.is_open)
        self.assertEqual(surf.boundary_edge_count, 0)
        # Analytic SDF of unit half-extent box: outside = norm(max(|p|-1, 0)), inside = max(|p|-1).
        probe = np.array([
            # Outside faces
            [1.3, 0.0, 0.0], [0.0, -1.25, 0.2], [0.1, 0.1, 1.5],
            # Outside sharp 90-deg edges (exact bisector and off-bisector, where naive face normals flip!)
            [1.1, 1.1, 0.0], [1.15, 1.02, 0.3], [1.02, 1.15, -0.4], [-1.05, 0.0, 1.2],
            # Outside sharp 90-deg corners (diagonal and skewed!)
            [1.1, 1.1, 1.1], [1.2, 1.01, 1.02], [-1.03, -1.04, 1.15],
            # Strictly inside near faces, edges, and corners
            [0.95, 0.0, 0.0], [0.96, 0.96, 0.0], [0.98, 0.95, 0.1],
            [0.97, 0.97, 0.97], [-0.99, 0.98, -0.97], [0.0, 0.0, 0.0],
        ], dtype=np.float64)
        got, _, _ = surf.signed_distance(probe)
        q = np.abs(probe) - 1.0
        expected = np.linalg.norm(np.maximum(q, 0.0), axis=1) + np.minimum(np.max(q, axis=1), 0.0)
        np.testing.assert_allclose(got, expected, atol=1e-6)
        self.assertTrue(np.all(got[:10] > 0.0), got[:10])
        self.assertTrue(np.all(got[10:] < 0.0), got[10:])

    def test_cylinder_and_sphere_signed_distance(self):
        cyl = P.PropSurface([_make_cylinder((0.0, 0.0, 0.0), radius=0.03, length=0.12, axis="Y", segments=32)])
        self.assertFalse(cyl.is_open)
        pts = np.array([
            [0.0, 0.0, 0.0],        # deep inside
            [0.025, 0.055, 0.0],    # inside near sharp cap rim
            [0.035, 0.065, 0.0],    # outside sharp cap rim
            [0.05, 0.0, 0.0],       # outside barrel
            [0.0, 0.08, 0.0],       # outside top cap
        ])
        sd, _, _ = cyl.signed_distance(pts)
        self.assertLess(sd[0], -0.028)
        self.assertLess(sd[1], -0.003)
        self.assertGreater(sd[2], 0.005)
        self.assertAlmostEqual(sd[3], 0.02, delta=0.001)
        self.assertAlmostEqual(sd[4], 0.02, delta=1e-6)

        sph = P.PropSurface([_make_sphere((0.1, 0.2, 0.3), radius=0.04, segs=24, rings=16)])
        self.assertFalse(sph.is_open)
        s_pts = np.array([[0.1, 0.2, 0.3], [0.12, 0.2, 0.3], [0.16, 0.2, 0.3]])
        s_sd, _, _ = sph.signed_distance(s_pts)
        self.assertLess(s_sd[0], -0.037)
        self.assertLess(s_sd[1], -0.017)
        self.assertGreater(s_sd[2], 0.019)

    def test_open_thin_shell_avoids_edge_and_backside_suction(self):
        plane_mesh = _make_open_plane((0.0, 0.0, 0.0), 0.1, 0.1, normal_axis="+Z")
        open_surf = P.PropSurface([plane_mesh])
        self.assertTrue(open_surf.is_open)
        self.assertEqual(open_surf.boundary_edge_count, 4)
        pts = np.array([
            [0.0, 0.0, 0.01],     # front above
            [0.0, 0.0, -0.005],   # slightly behind front face -> penetrates
            [0.0, 0.0, -0.06],    # far behind (> max_back_depth=0.02) -> treated as outside (no suction)
            [0.14, 0.0, -0.005],  # off the side past boundary edge -> positive outside
        ])
        sd, _, _ = open_surf.signed_distance(pts, max_back_depth=0.02)
        self.assertAlmostEqual(sd[0], 0.01, delta=1e-6)
        self.assertAlmostEqual(sd[1], -0.005, delta=1e-6)
        self.assertGreater(sd[2], 0.05)
        self.assertGreater(sd[3], 0.03)

        # With explicit shell_thickness, symmetric thin sheet works from BOTH sides.
        thick_surf = P.PropSurface([plane_mesh], shell_thickness=0.004)
        sd_t, _, _ = thick_surf.signed_distance(np.array([
            [0.0, 0.0, 0.005],   # outside front
            [0.0, 0.0, 0.001],   # inside front half-thickness
            [0.0, 0.0, -0.001],  # inside back half-thickness
            [0.0, 0.0, -0.005],  # outside back
        ]))
        self.assertAlmostEqual(sd_t[0], 0.003, delta=1e-6)
        self.assertAlmostEqual(sd_t[1], -0.001, delta=1e-6)
        self.assertAlmostEqual(sd_t[2], -0.001, delta=1e-6)
        self.assertAlmostEqual(sd_t[3], 0.003, delta=1e-6)

    def test_aabb_early_out_skips_distant_points(self):
        surf = P.PropSurface([_make_box((0.0, 0.0, 0.0), (0.05, 0.05, 0.05))])
        far = np.array([[5.0, 5.0, 5.0], [6.0, 5.0, 5.0]])
        self.assertGreater(surf.aabb_distance(far), 8.0)
        sd, hits, _ = surf.signed_distance(far, reach=0.2)
        self.assertTrue(np.all(np.isinf(sd)))
        self.assertTrue(np.all(np.isnan(hits)))

    def test_inward_wound_closed_solid_auto_flips_and_degenerate_preserves_closed(self):
        verts, tris = _make_box((50.0, -30.0, 20.0), (1.0, 1.0, 1.0))
        inward_tris = tris[:, [0, 2, 1]].copy()
        # Also append a zero-area degenerate triangle on an existing edge: must stay closed!
        degen = np.array([[0, 1, 0]], dtype=np.int64)
        surf = P.PropSurface([(verts, np.vstack([inward_tris, degen]))], strict=True)
        self.assertFalse(surf.is_open)
        pts = np.array([[50.0, -30.0, 20.0], [51.2, -30.0, 20.0]], dtype=np.float64)
        sd, _, _ = surf.signed_distance(pts)
        self.assertAlmostEqual(sd[0], -1.0, delta=1e-6)
        self.assertAlmostEqual(sd[1], 0.2, delta=1e-6)
        # All-degenerate or NaN props must be rejected in strict mode.
        with self.assertRaises(ValueError):
            P.PropSurface([(verts, degen)], strict=True)
        nan_verts = verts.copy()
        nan_verts[0, 0] = np.nan
        with self.assertRaises(ValueError):
            P.PropSurface([(nan_verts, tris)], strict=True)

    def test_mixed_closed_and_open_and_overlapping_union_sdf_and_deep_interior(self):
        # Mixing an open plane with a closed cube must NEVER weaken the closed cube's interior SDF.
        cube = _make_box((0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
        plane = _make_open_plane((10.0, 0.0, 0.0), 0.5, 0.5, normal_axis="+Z")
        mixed = P.PropSurface([cube, plane])
        sd_center, _, _ = mixed.signed_distance(np.array([[0.0, 0.0, 0.0]]), reach=0.2, max_back_depth=0.05)
        # Even though reach=0.2 < 1.0 (deep interior > reach!), closed solid containment catches it!
        self.assertAlmostEqual(sd_center[0], -1.0, delta=1e-6)
        # Overlapping closed solids: point inside cube A near face of cube B stays strictly negative.
        cube_b = _make_box((1.5, 0.0, 0.0), (1.0, 1.0, 1.0))
        union = P.PropSurface([cube, cube_b])
        sd_u, _, _ = union.signed_distance(np.array([[0.75, 0.0, 0.0]]), reach=2.0)
        self.assertLess(sd_u[0], -0.24)

    def test_exact_vertex_depth_never_hidden_on_dense_mesh(self):
        # 350 points: 1 deeply penetrating vertex (-2.0 r) and 349 clear (+1.0 r).
        sd_r = np.full(350, 1.0, dtype=np.float64)
        sd_r[0] = -2.0
        contact_sd, exact_depth = P._robust_contact_sd(sd_r)
        self.assertAlmostEqual(contact_sd, 1.0, delta=1e-6)
        self.assertAlmostEqual(exact_depth, 2.0, delta=1e-6)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class HandPropSolverTests(unittest.TestCase):
    def _cylinder_in_palm(self, skel, hand, radius=0.020, palm_offset=0.042, z_offset=-0.035):
        """Place a horizontal handle cylinder directly in front of the left hand's palm."""
        mid_k = skel.heads[hand.fingers[1].joints[0]]
        center = mid_k + hand.palm_normal * palm_offset + np.array([0.0, 0.0, z_offset])
        return P.PropSurface([_make_cylinder(center, radius=radius, length=0.14, axis="Y", segments=24)])

    def test_cylinder_power_wrap_contacts_multiple_digits_with_zero_clipping(self):
        skel, hand, hs = _synthetic_hand()
        prop = self._cylinder_in_palm(skel, hand, radius=0.020, palm_offset=0.036, z_offset=-0.014)
        res = HP.solve_hand_grab(hs, prop, mode="WRAP", grip_style="POWER", armature_handle=ARM_HANDLE)
        self.assertTrue(res["complete"])
        self.assertEqual(res["outside_limits"], {})
        self.assertLessEqual(res["max_penetration_finger_radii"], 0.05, res["digits"])
        self.assertGreaterEqual(len(res["contacted_digits"]), 4, res["contacted_digits"])
        self.assertIn("thumb", res["contacted_digits"], res["digits"])
        self.assertEqual(len(res["operations"]), 15)
        self.assertTrue(all(op["kind"] == "bone_set" and op["target"] == ARM_HANDLE for op in res["operations"]))
        thumb_d = next(d for d in res["digits"] if d["role"] == "thumb")
        self.assertLessEqual(thumb_d["depth_finger_radii"], 0.05)

    def test_flat_box_surface_rest_has_zero_clipping(self):
        skel, hand, hs = _synthetic_hand()
        mid_k = skel.heads[hand.fingers[1].joints[0]]
        # Flat vertical slab right in front of the palm surface (palm normal is -X).
        center = mid_k + hand.palm_normal * 0.055 + np.array([0.0, 0.0, -0.025])
        box = P.PropSurface([_make_box(center, (0.025, 0.08, 0.08))])
        res = HP.solve_hand_grab(hs, box, mode="WRAP", grip_style="SURFACE")
        self.assertTrue(res["complete"])
        self.assertEqual(res["outside_limits"], {})
        self.assertLessEqual(res["max_penetration_finger_radii"], 0.05, res["digits"])
        self.assertGreaterEqual(len(res["contacted_digits"]), 3, res["contacted_digits"])

    def test_pinch_grip_wraps_thumb_and_index_cleanly(self):
        skel, hand, hs = _synthetic_hand()
        idx_k = skel.heads[hand.fingers[0].joints[0]]
        center = idx_k + hand.palm_normal * 0.038 + np.array([0.0, -0.004, -0.030])
        rod = P.PropSurface([_make_cylinder(center, radius=0.012, length=0.035, axis="Y", segments=20)])
        res = HP.solve_hand_grab(hs, rod, mode="WRAP", grip_style="PINCH")
        self.assertTrue(res["complete"])
        self.assertEqual(res["outside_limits"], {})
        self.assertLessEqual(res["max_penetration_finger_radii"], 0.05, res["digits"])
        self.assertIn("index", res["contacted_digits"])
        # Ring/little fingers stay within pinch relaxation bounds.
        for role in ("ring", "little"):
            d = next(item for item in res["digits"] if item["role"] == role)
            first_bone = next(iter(d["angles"].values()))
            self.assertLessEqual(first_bone[0], 55.0)

    def test_resolve_backs_out_only_clipping_digits_and_leaves_clear_digits_untouched(self):
        skel, hand, hs = _synthetic_hand()
        prop = self._cylinder_in_palm(skel, hand, radius=0.020, palm_offset=0.044, z_offset=-0.032)
        # Curl index and middle right through the cylinder; leave ring and little clear at 2 deg.
        init = {j: (0.0, 0.0, 0.0) for d in hand.digits for j in d.joints}
        for k in (1, 2):  # index, middle
            init[hand.digits[k].joints[0]] = (42.0, 0.0, 0.0)
            init[hand.digits[k].joints[1]] = (25.0, 0.0, 0.0)
        for k in (3, 4):  # ring, little clear
            init[hand.digits[k].joints[0]] = (2.0, 0.0, 0.0)
        skel2 = _pose_skeleton(skel, hand, init)
        (hand2,) = H.set_palm_normals(H.find_hands(skel2))
        hs2 = S.HandSkin(hand2, F.tube_skin(skel, radius=0.0075))
        # Confirm pre-clipping actually penetrates before RESOLVE.
        pc = P.PropContact(hs2, prop)
        before_pos = hs2.skin.deform(skel2, skel2.posed)
        before_idx = pc.measure_digit(before_pos, 1)["depth_radii"]
        self.assertGreater(before_idx, 0.3, "Expected pre-clipping before RESOLVE")

        res = HP.solve_hand_grab(hs2, prop, mode="RESOLVE")
        self.assertTrue(res["complete"])
        self.assertEqual(res["outside_limits"], {})
        self.assertLessEqual(res["max_penetration_finger_radii"], 0.05, res["digits"])
        # Clear digits (ring & little) stayed untouched.
        for k in (3, 4):
            j0 = hand2.digits[k].joints[0]
            self.assertAlmostEqual(res["angles"][j0][0], 2.0, delta=0.1)

    def test_release_blends_smoothly_toward_rest_and_respects_digit_subset(self):
        skel, hand, _ = _synthetic_hand()
        init = {j: (40.0, 0.0, 0.0) for d in hand.digits for j in d.joints}
        skel2 = _pose_skeleton(skel, hand, init)
        (hand2,) = H.set_palm_normals(H.find_hands(skel2))
        hs2 = S.HandSkin(hand2, F.tube_skin(skel, radius=0.0075))
        # Partial release on index only.
        half = HP.solve_hand_grab(hs2, None, mode="RELEASE", open_factor=0.5, digits=["index"])
        idx0 = hand2.digits[1].joints[0]
        mid0 = hand2.digits[2].joints[0]
        self.assertAlmostEqual(half["angles"][idx0][0], 20.0, delta=0.5)
        self.assertAlmostEqual(half["angles"][mid0][0], 40.0, delta=0.5)
        # Full release on all digits.
        full = HP.solve_hand_grab(hs2, None, mode="RELEASE", open_factor=1.0)
        for j in full["angles"]:
            for v in full["angles"][j]:
                self.assertAlmostEqual(v, 0.0, delta=1e-6)

    def test_self_collision_separation_keeps_adjacent_fingers_apart(self):
        skel, hand, hs = _synthetic_hand()
        prop = self._cylinder_in_palm(skel, hand, radius=0.018, palm_offset=0.042, z_offset=-0.032)
        # Start with index and middle spread aggressively toward each other so they overlap.
        warm = {j: (0.0, 0.0, 0.0) for d in hand.digits for j in d.joints}
        warm[hand.fingers[0].joints[0]] = (0.0, -14.0, 0.0)  # index toward middle
        warm[hand.fingers[1].joints[0]] = (0.0, 14.0, 0.0)   # middle toward index
        res = HP.solve_hand_grab(hs, prop, mode="WRAP", grip_style="POWER",
                                 spread_to_fit=False, initial_angles=warm)
        self.assertEqual(res["outside_limits"], {})
        self.assertLessEqual(res["max_penetration_finger_radii"], 0.05)
        self.assertLessEqual(res["finger_self_contacts"]["index-middle"]["depth_finger_radii"], 0.09)

    def test_warm_start_handles_moving_prop_smoothly(self):
        skel, hand, hs = _synthetic_hand()
        prop1 = self._cylinder_in_palm(skel, hand, radius=0.020, palm_offset=0.048, z_offset=-0.032)
        prop2 = self._cylinder_in_palm(skel, hand, radius=0.020, palm_offset=0.038, z_offset=-0.032)
        res1 = HP.solve_hand_grab(hs, prop1, mode="WRAP", grip_style="POWER")
        res2 = HP.solve_hand_grab(hs, prop2, mode="WRAP", grip_style="POWER",
                                  warm_cmc=res1["angles"][hand.thumb.joints[0]])
        self.assertEqual(res2["outside_limits"], {})
        self.assertLessEqual(res2["max_penetration_finger_radii"], 0.05)
        self.assertGreaterEqual(len(res2["contacted_digits"]), 4)

    def test_budget_exhaustion_stops_at_last_clear_never_hi_flex(self):
        skel, hand, hs = _synthetic_hand()
        prop = self._cylinder_in_palm(skel, hand, radius=0.020, palm_offset=0.036, z_offset=-0.014)
        # Direct sweep_joint with expired budget MUST return "budget" and keep joint at 0 deg (never 90 deg!).
        solver = Solver(hs, None, Budget(0.0, started=0.0))
        pc = P.PropContact(hs, prop, rest_positions=solver.rest.positions)
        deformer = D.DigitDeformer(solver, pc)
        angles = {j: (0.0, 0.0, 0.0) for j in solver.joints}
        deformer.sync(angles)
        j0 = hand.digits[1].joints[0]
        stop = D.sweep_joint(solver, deformer, pc, 1, 0, angles, 0.02, 90.0)
        self.assertEqual(stop, "budget")
        self.assertAlmostEqual(angles[j0][0], 0.0, delta=1e-6)
        # Full solve_hand_grab with expired budget reports complete=False and omits unverified operations.
        res = HP.solve_hand_grab(hs, prop, mode="WRAP", budget=Budget(0.0, started=0.0))
        self.assertFalse(res["complete"])
        self.assertEqual(res["operations"], [])
        for d in res["digits"]:
            self.assertEqual(d["stopped_by"], "budget")

    def test_deep_interior_penetration_is_detected_and_reported_still_penetrating(self):
        skel, hand, hs = _synthetic_hand()
        # Huge closed cube (half-extent 0.40 m > 50 * r) fully burying the entire hand.
        giant = P.PropSurface([_make_box(hand.wrist, (0.40, 0.40, 0.40))])
        res = HP.solve_hand_grab(hs, giant, mode="RESOLVE", digits=["index"])
        idx_d = next(d for d in res["digits"] if d["role"] == "index")
        self.assertEqual(idx_d["stopped_by"], "still_penetrating")
        self.assertFalse(idx_d["contacted"])
        self.assertEqual(res["contacted_digits"], [])
        self.assertGreater(res["max_penetration_finger_radii"], 10.0)

    def test_digit_filter_preserves_inactive_live_pose_and_rejects_absent_role(self):
        skel, hand, _ = _synthetic_hand()
        # Pose middle/ring bent and little past limit (105 deg) to verify inactive digits stay unclamped!
        init = {j: (0.0, 0.0, 0.0) for d in hand.digits for j in d.joints}
        init[hand.digits[2].joints[0]] = (45.0, 0.0, 0.0)
        init[hand.digits[3].joints[0]] = (50.0, 0.0, 0.0)
        init[hand.digits[4].joints[0]] = (105.0, 0.0, 0.0)
        skel2 = _pose_skeleton(skel, hand, init)
        (hand2,) = H.set_palm_normals(H.find_hands(skel2))
        hs2 = S.HandSkin(hand2, F.tube_skin(skel, radius=0.0075))
        prop = self._cylinder_in_palm(skel2, hand2, radius=0.020, palm_offset=0.038, z_offset=-0.016)
        res = HP.solve_hand_grab(hs2, prop, mode="WRAP", start_from="REST",
                                 digits=["thumb", "index"], armature_handle=ARM_HANDLE)
        self.assertTrue(res["complete"])
        self.assertEqual(len(res["operations"]), 6)
        self.assertAlmostEqual(res["angles"][hand2.digits[2].joints[0]][0], 45.0, delta=0.2)
        self.assertAlmostEqual(res["angles"][hand2.digits[3].joints[0]][0], 50.0, delta=0.2)
        self.assertAlmostEqual(res["angles"][hand2.digits[4].joints[0]][0], 105.0, delta=0.2)
        # Missing digit role on a 3-finger hand (no ring) raises HandError.
        skel_3f = F.hand_bones(fingers=3).skeleton()
        (hand_3f,) = H.set_palm_normals(H.find_hands(skel_3f))
        hs_3f = S.HandSkin(hand_3f, F.tube_skin(skel_3f, radius=0.0075))
        with self.assertRaises(HandError):
            HP.solve_hand_grab(hs_3f, prop, mode="WRAP", digits=["ring"])

    def test_thin_open_sheet_wraps_cleanly_from_both_sides_and_deformer_is_pure(self):
        skel, hand, hs = _synthetic_hand()
        mid_k = skel.heads[hand.fingers[1].joints[0]]
        # Open plane facing +X (opposite palm normal -X): default symmetric thin-sheet thickness stops cleanly!
        sheet_pos = mid_k + hand.palm_normal * 0.042 + np.array([0.0, 0.0, -0.025])
        sheet = P.PropSurface([_make_open_plane(sheet_pos, 0.08, 0.08, normal_axis="+X")])
        self.assertTrue(sheet.is_open)
        res = HP.solve_hand_grab(hs, sheet, mode="WRAP", grip_style="SURFACE", digits=["index"])
        self.assertTrue(res["complete"])
        self.assertLessEqual(res["max_penetration_finger_radii"], 0.06, res["digits"])
        self.assertIn("index", res["contacted_digits"])
        # DigitDeformer.deform must not mutate _posed_buf.
        solver = res["solver"]
        pc = P.PropContact(hs, sheet, rest_positions=solver.rest.positions)
        deformer = D.DigitDeformer(solver, pc)
        angles = {j: (0.0, 0.0, 0.0) for j in solver.joints}
        deformer.sync(angles)
        before_buf = deformer._posed_buf.copy()
        trial = dict(angles)
        trial[hand.digits[1].joints[0]] = (60.0, 0.0, 0.0)
        deformer.deform(1, trial)
        np.testing.assert_array_equal(deformer._posed_buf, before_buf)
        # Empty-skin digit returns "no_skin" and never curls to hi_flex.
        pc.digit_vertices[1] = np.zeros(0, dtype=np.int64)
        pc.digit_self_body_mask[1] = np.zeros(0, dtype=bool)
        deformer_empty = D.DigitDeformer(solver, pc)
        deformer_empty.sync(angles)
        stops = D.wrap_finger(solver, deformer_empty, pc, 1, angles, 0.02, "POWER", True, None)
        self.assertEqual(stops, ["no_skin", "no_skin", "no_skin"])
        self.assertAlmostEqual(angles[hand.digits[1].joints[0]][0], 0.0, delta=1e-6)


@unittest.skipIf(action_catalog is None, required_skip("angelo_agent imports unavailable"))
class HandGrabSpecAndRegistryTests(unittest.TestCase):
    def test_action_is_deferred_and_validates_valid_forms(self):
        self.assertIn("hand_grab_prop", DEFERRED_ACTIONS)
        self.assertIn("angelo_rig_hand_grab", DEFERRED_TOOLS)
        self.assertIn("angelo_rig_hand_grab", TOOL_MAP)
        self.assertTrue(TOOL_MAP["angelo_rig_hand_grab"]["annotations"]["readOnlyHint"])

        op = {"kind": "hand_grab_prop", "target": ARM_HANDLE, "parameters": {
            "props": ["$mug", {"object": PROP_HANDLE}], "mesh": MESH_HANDLE,
            "mode": "WRAP", "grip_style": "POWER", "side": "LEFT",
            "digits": ["thumb", "index", "middle"], "clearance": 0.03,
            "limits": [{"bone": "LeftHandIndex1", "flex": [-10, 80]}],
        }}
        canon = action_catalog.validate_operation(op)
        self.assertEqual(canon["parameters"]["props"], ["$mug", PROP_HANDLE])
        self.assertEqual(canon["parameters"]["mesh"], MESH_HANDLE)
        self.assertEqual(action_catalog.affected_references(op), (ARM_HANDLE, "$mug", PROP_HANDLE, MESH_HANDLE))
        deps = action_catalog.resource_dependencies(op)
        self.assertEqual(deps["mutates"], ["object", "pose"])
        self.assertFalse(deps["private_action"])

        # Keyframing / multi-frame baking requests private_action and animation family.
        bake_op = {"kind": "hand_grab_prop", "target": ARM_HANDLE, "parameters": {
            "props": [PROP_HANDLE], "keyframe": True, "frame_start": 1, "frame_end": 11, "frame_step": 2,
        }}
        bake_deps = action_catalog.resource_dependencies(bake_op)
        self.assertEqual(bake_deps["mutates"], ["object", "pose", "animation"])
        self.assertTrue(bake_deps["private_action"])

        # RELEASE allows omitting props.
        rel_op = {"kind": "hand_grab_prop", "target": ARM_HANDLE, "parameters": {"mode": "RELEASE", "open_factor": 0.5}}
        self.assertEqual(action_catalog.validate_operation(rel_op)["parameters"]["props"], [])

    def test_invalid_action_parameters_are_refused(self):
        bad_params = [
            {"mode": "WRAP", "props": []},                                 # empty props in WRAP
            {"mode": "RESOLVE"},                                           # missing props in RESOLVE
            {"props": [ARM_HANDLE]},                                       # target armature as prop
            {"props": [PROP_HANDLE], "mesh": ARM_HANDLE},                  # target armature as mesh
            {"props": [PROP_HANDLE, PROP_HANDLE]},                         # duplicate props
            {"props": [f"scn:{'a' * 32}:{i}" for i in range(9)]},          # >8 props
            {"props": [PROP_HANDLE], "hand": "LeftHand", "side": "LEFT"},  # both hand and side
            {"props": [PROP_HANDLE], "palm_normal": [0, 0, 0]},            # zero palm_normal
            {"props": [PROP_HANDLE], "clearance": -0.5},                   # clearance below min
            {"props": [PROP_HANDLE], "clearance": 2.5},                    # clearance above max
            {"props": [PROP_HANDLE], "frame_start": 1},                    # missing frame_end
            {"props": [PROP_HANDLE], "frame_start": 10, "frame_end": 5},   # start > end
            {"props": [PROP_HANDLE], "frame_start": 1, "frame_end": 300},  # >250 frames
            {"props": [PROP_HANDLE], "limits": [{"bone": "B", "flex": [50, 10]}]},  # lo > hi
        ]
        for params in bad_params:
            with self.subTest(params=params), self.assertRaises(ValueError):
                action_catalog.validate_operation({"kind": "hand_grab_prop", "target": ARM_HANDLE, "parameters": params})

    def test_rig_hand_grab_tool_validation(self):
        ok = validate_call("angelo_rig_hand_grab", {
            "armature": ARM_HANDLE, "props": [PROP_HANDLE, PROP2_HANDLE], "side": "LEFT",
            "mode": "WRAP", "grip_style": "PINCH", "digits": ["thumb", "index"], "clearance": 0.01,
        })
        self.assertEqual(ok["props"], [PROP_HANDLE, PROP2_HANDLE])
        # RELEASE without props is allowed.
        self.assertEqual(validate_call("angelo_rig_hand_grab", {"armature": ARM_HANDLE, "mode": "RELEASE"})["mode"],
                         "RELEASE")
        for bad in (
            {"armature": ARM_HANDLE},                                        # missing props in WRAP
            {"armature": ARM_HANDLE, "props": [ARM_HANDLE]},                 # armature as prop
            {"armature": ARM_HANDLE, "props": [PROP_HANDLE], "hand": "L", "side": "LEFT"},
            {"armature": ARM_HANDLE, "props": [PROP_HANDLE], "digits": ["pinky"]},
            {"armature": ARM_HANDLE, "props": [PROP_HANDLE], "shell_thickness": -0.1},
            {"armature": ARM_HANDLE, "props": [PROP_HANDLE], "shell_thickness": 6.0},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_call("angelo_rig_hand_grab", bad)
        ok_thick = validate_call("angelo_rig_hand_grab", {
            "armature": ARM_HANDLE, "props": [PROP_HANDLE], "shell_thickness": 0.4,
        })
        self.assertAlmostEqual(ok_thick["shell_thickness"], 0.4)

    def test_hand_side_regex_and_derived_checks_invalidation(self):
        from types import SimpleNamespace
        mk = lambda name, x: SimpleNamespace(name=name, wrist=(x, 0.0, 0.0))
        self.assertEqual(hand_grab_spec.hand_side(mk("BrightHand.L", -0.2)), "LEFT")
        self.assertEqual(hand_grab_spec.hand_side(mk("L0_hand.R", 0.2)), "RIGHT")
        self.assertEqual(hand_grab_spec.hand_side(mk("Bip01 L Hand", 0.0)), "LEFT")
        self.assertEqual(hand_grab_spec.hand_side(mk("Bip01 R Hand", 0.0)), "RIGHT")
        self.assertEqual(hand_grab_spec.hand_side(mk("mixamorig:RightHand", 0.0)), "RIGHT")
        # "BrightHand" at X=0 has no valid side token -> must raise ambiguous instead of matching "right"!
        with self.assertRaises(ValueError):
            hand_grab_spec.hand_side(mk("BrightHand", 0.0))

        # derived_checks: hand_grab_prop drops earlier bone check on same armature, and drops
        # keyframes/nla checks ONLY when keyframing/baking.
        bone_op = action_catalog.validate_operation({
            "kind": "bone_set", "target": ARM_HANDLE,
            "parameters": {"bone": "LeftHandIndex1", "rotation": [0.2, 0.0, 0.0]},
        })
        grab_nokey = action_catalog.validate_operation({
            "kind": "hand_grab_prop", "target": ARM_HANDLE, "parameters": {"props": [PROP_HANDLE]},
        })
        grab_key = action_catalog.validate_operation({
            "kind": "hand_grab_prop", "target": ARM_HANDLE,
            "parameters": {"props": [PROP_HANDLE], "keyframe": True},
        })
        key_op = action_catalog.validate_operation({
            "kind": "property_keyframe", "target": ARM_HANDLE,
            "parameters": {"frame": 1, "values": {"show_in_front": True}},
        })
        nla_op = action_catalog.validate_operation({
            "kind": "nla_push_down", "target": ARM_HANDLE, "parameters": {},
        })
        checks_after_grab = derived_checks.derive_checks([bone_op, grab_nokey])
        self.assertFalse(any(c["kind"] == "bone" for c in checks_after_grab), checks_after_grab)
        self.assertTrue(any(c["kind"] == "keyframes" for c in derived_checks.derive_checks([key_op, grab_nokey])))
        self.assertTrue(any(c["kind"] == "nla" for c in derived_checks.derive_checks([nla_op, grab_nokey])))
        self.assertFalse(any(c["kind"] == "keyframes" for c in derived_checks.derive_checks([key_op, grab_key])))
        self.assertFalse(any(c["kind"] == "nla" for c in derived_checks.derive_checks([nla_op, grab_key])))


if __name__ == "__main__":
    unittest.main()
