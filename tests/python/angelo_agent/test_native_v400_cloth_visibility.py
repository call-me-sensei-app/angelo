# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 full-ROM pose battery & multi-camera skin visibility audit.

Runs purely with Python + NumPy (no Blender, no GPU, no display) and verifies:
1. Pure-Python/no-NumPy importability of pose specs and visibility module.
2. Complete FULL/EXTENDED pose batteries (including arms_down, arms_back, leg_split_l/r).
3. Rest-angle-calibrated ``arms_down`` adduction across T-pose, A-pose, already-down, and yawed rigs.
4. Anatomical body-vertex region classification & hit-triangle region mapping.
5. Multi-camera Z-buffer ``poke_through`` detection (front, back, 360-degree, depth accuracy).
6. Zero-penetration ``open_gap`` detection through a wide open kimono sleeve (including solidified
   double-walled sleeves) AND proof that adding a close-fitting under-sleeve eliminates the gap.
7. Pure-Python annotated diagnostic PNG output (valid PNG header, red poke & amber gap highlights).
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import contextlib
import importlib
import math
import struct
import subprocess
import sys
import tempfile
import types
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import cloth_refit_pose_spec as pose_spec  # noqa: E402
from angelo_agent.cloth_refit_orient import AvatarOrient, identity_orient  # noqa: E402
from angelo_agent.cloth_refit_poses import calibrated_adduct_to_side_degrees  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None


def _closed_capsule_mesh(p0, p1, radius, segs=24, rings=10, cap_rings=4):
    """Build a watertight outward-wound triangulated capsule between 3D endpoints ``p0`` and ``p1``."""
    a = np.asarray(p0, dtype=np.float64)
    b = np.asarray(p1, dtype=np.float64)
    axis = b - a
    length = float(np.linalg.norm(axis))
    u = axis / max(length, 1e-8)
    ref = np.array([0.0, 1.0, 0.0]) if abs(u[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    e1 = np.cross(u, ref)
    e1 /= float(np.linalg.norm(e1))
    e2 = np.cross(u, e1)

    verts, ring_ids = [], []
    # Bottom pole
    bot_pole = len(verts)
    verts.append(a - u * radius)
    # Bottom hemisphere rings
    for i in range(1, cap_rings):
        phi = -0.5 * math.pi + (0.5 * math.pi) * (i / float(cap_rings))
        c, s = math.cos(phi), math.sin(phi)
        row = []
        for k in range(segs):
            th = 2.0 * math.pi * k / segs
            pt = a + radius * (c * (math.cos(th) * e1 + math.sin(th) * e2) + s * u)
            row.append(len(verts))
            verts.append(pt)
        ring_ids.append(row)
    # Cylinder body rings
    for i in range(rings + 1):
        t = i / float(rings)
        ctr = a + axis * t
        row = []
        for k in range(segs):
            th = 2.0 * math.pi * k / segs
            pt = ctr + radius * (math.cos(th) * e1 + math.sin(th) * e2)
            row.append(len(verts))
            verts.append(pt)
        ring_ids.append(row)
    # Top hemisphere rings
    for i in range(1, cap_rings):
        phi = (0.5 * math.pi) * (i / float(cap_rings))
        c, s = math.cos(phi), math.sin(phi)
        row = []
        for k in range(segs):
            th = 2.0 * math.pi * k / segs
            pt = b + radius * (c * (math.cos(th) * e1 + math.sin(th) * e2) + s * u)
            row.append(len(verts))
            verts.append(pt)
        ring_ids.append(row)
    top_pole = len(verts)
    verts.append(b + u * radius)

    tris = []
    first_r = ring_ids[0]
    for k in range(segs):
        tris.append((bot_pole, first_r[(k + 1) % segs], first_r[k]))
    for r in range(len(ring_ids) - 1):
        r0, r1 = ring_ids[r], ring_ids[r + 1]
        for k in range(segs):
            kn = (k + 1) % segs
            tris.append((r0[k], r0[kn], r1[kn]))
            tris.append((r0[k], r1[kn], r1[k]))
    last_r = ring_ids[-1]
    for k in range(segs):
        tris.append((top_pole, last_r[k], last_r[(k + 1) % segs]))
    return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int32)


def _open_tube_mesh(p0, p1, r0, r1, segs=24, rings=10, *, thicken=0.0, arc_gap_deg=0.0):
    """Build an open-ended conical sleeve/shirt tube (optionally solidified or with an angular slit)."""
    a = np.asarray(p0, dtype=np.float64)
    b = np.asarray(p1, dtype=np.float64)
    axis = b - a
    u = axis / max(float(np.linalg.norm(axis)), 1e-8)
    ref = np.array([0.0, 1.0, 0.0]) if abs(u[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    e1 = np.cross(u, ref)
    e1 /= float(np.linalg.norm(e1))
    e2 = np.cross(u, e1)

    gap_rad = math.radians(arc_gap_deg)
    open_arc = gap_rad > 1e-4
    n_s = segs + (1 if open_arc else 0)
    ang_lo = 0.5 * gap_rad
    ang_hi = 2.0 * math.pi - 0.5 * gap_rad

    def _build_shell(rad_offset, flip):
        verts = []
        for i in range(rings + 1):
            t = i / float(rings)
            ctr = a + axis * t
            rad = (r0 * (1.0 - t) + r1 * t) + rad_offset
            for k in range(n_s):
                th = ang_lo + (ang_hi - ang_lo) * (k / float(segs)) if open_arc else (2.0 * math.pi * k / segs)
                verts.append(ctr + rad * (math.cos(th) * e1 + math.sin(th) * e2))
        tris = []
        k_max = segs if open_arc else segs
        for i in range(rings):
            for k in range(k_max):
                kn = (k + 1) if open_arc else ((k + 1) % segs)
                v00, v01 = i * n_s + k, i * n_s + kn
                v10, v11 = (i + 1) * n_s + k, (i + 1) * n_s + kn
                if not flip:
                    tris.append((v00, v01, v11))
                    tris.append((v00, v11, v10))
                else:
                    tris.append((v00, v11, v01))
                    tris.append((v00, v10, v11))
        return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int32)

    ov, ot = _build_shell(0.0, False)
    if thicken > 0.0:
        iv, it = _build_shell(-thicken, True)
        return np.vstack([ov, iv]), np.vstack([ot, it + len(ov)])
    return ov, ot


def _merge_parts(parts):
    vs, ts, off = [], [], 0
    for v, t in parts:
        vs.append(v)
        ts.append(t + off)
        off += len(v)
    return np.vstack(vs), np.vstack(ts)


def _decode_png_rgb(path):
    data = Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, width, height, idat = 8, 0, 0, bytearray()
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit_depth, color_type, *_ = struct.unpack(">IIBBBBB", chunk)
            assert bit_depth == 8 and color_type == 2
        elif tag == b"IDAT":
            idat.extend(chunk)
    raw = zlib.decompress(bytes(idat))
    stride = 1 + width * 3
    rows = [np.frombuffer(raw[r * stride + 1:(r + 1) * stride], dtype=np.uint8).reshape(width, 3) for r in range(height)]
    return width, height, np.stack(rows, axis=0)


class FullRomPoseSpecTests(unittest.TestCase):
    def test_bare_import_without_numpy_or_bpy(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; sys.modules['bpy'] = None; "
            "from angelo_agent import cloth_refit_pose_spec as ps, cloth_visibility_math as vm; "
            "assert 'arms_down' in ps.POSE_DEFINITIONS; "
            "assert 'arms_back' in ps.POSE_DEFINITIONS; "
            "assert len(vm.resolve_camera_names(8)) == 8; "
            "assert len(vm.resolve_camera_names(10)) == 10"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_full_and_extended_pose_batteries_are_complete(self):
        required = {
            "arms_raised", "arms_forward", "arms_down", "arms_back",
            "torso_twist_l", "torso_twist_r", "crouch_bend", "shoulder_shrug", "stride_step",
            "seated_chair", "deep_squat", "cross_body_reach", "arm_overhead",
            "leg_split_l", "leg_split_r",
        }
        for pid in required:
            self.assertIn(pid, pose_spec.POSE_DEFINITIONS)
            self.assertIn(pid, pose_spec.POSE_PROFILES["FULL"])
            self.assertIn(pid, pose_spec.POSE_PROFILES["EXTENDED"])
        self.assertTrue(set(pose_spec.POSE_PROFILES["FULL"]).issubset(set(pose_spec.POSE_PROFILES["EXTENDED"])))
        self.assertIn("arms_down", pose_spec.BILATERAL_POSE_ROLES)
        self.assertIn("arms_back", pose_spec.BILATERAL_POSE_ROLES)

    def test_arms_down_calibrated_for_t_pose_a_pose_and_already_down(self):
        # T-pose (0 deg below horizontal) -> full -72 deg drop
        d_t_l = calibrated_adduct_to_side_degrees((1.0, 0.0, 0.0), 72.0, is_left=True)
        d_t_r = calibrated_adduct_to_side_degrees((-1.0, 0.0, 0.0), 72.0, is_left=False)
        self.assertAlmostEqual(d_t_l, -72.0, places=3)
        self.assertAlmostEqual(d_t_r, -72.0, places=3)

        # 45 deg A-pose -> only -27 deg drop (never crashes into hips!)
        s45 = math.sqrt(0.5)
        d_a_l = calibrated_adduct_to_side_degrees((s45, 0.0, -s45), 72.0, is_left=True)
        self.assertAlmostEqual(d_a_l, -27.0, places=3)

        # Already hanging at 80 deg below horizontal -> 0 deg (clamped safely)
        d_low = calibrated_adduct_to_side_degrees((math.cos(math.radians(80.0)), 0.0, -math.sin(math.radians(80.0))), 72.0, is_left=True)
        self.assertEqual(d_low, 0.0)

        # 90 deg yawed avatar: canonical left (+X) points along world +Y
        orient90 = AvatarOrient(origin_xy=(0.0, 0.0), cos_yaw=0.0, sin_yaw=1.0, yaw_deg=90.0, is_canonical=False)
        d_yaw = calibrated_adduct_to_side_degrees((0.0, s45, -s45), 72.0, orient=orient90, is_left=True)
        self.assertAlmostEqual(d_yaw, -27.0, places=3)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class ClothVisibilityAuditMathTests(unittest.TestCase):
    def _build_torso_with_arm_body(self, *, arm_up=False):
        """Watertight torso + head + legs + left/right arms for multi-camera visibility tests."""
        torso_v, torso_t = _closed_capsule_mesh((0.0, 0.0, 0.85), (0.0, 0.0, 1.32), 0.14, segs=28, rings=12)
        head_v, head_t = _closed_capsule_mesh((0.0, 0.0, 1.48), (0.0, 0.0, 1.56), 0.085, segs=18, rings=6)
        leg_l_v, leg_l_t = _closed_capsule_mesh((0.08, 0.0, 0.10), (0.08, 0.0, 0.78), 0.06, segs=16, rings=8)
        leg_r_v, leg_r_t = _closed_capsule_mesh((-0.08, 0.0, 0.10), (-0.08, 0.0, 0.78), 0.06, segs=16, rings=8)
        if arm_up:
            arm_l_p0, arm_l_p1 = (0.16, 0.0, 1.30), (0.48, 0.0, 1.56)
            arm_r_p0, arm_r_p1 = (-0.16, 0.0, 1.30), (-0.48, 0.0, 1.56)
        else:
            arm_l_p0, arm_l_p1 = (0.16, 0.0, 1.30), (0.50, 0.0, 1.04)
            arm_r_p0, arm_r_p1 = (-0.16, 0.0, 1.30), (-0.50, 0.0, 1.04)
        arm_l_v, arm_l_t = _closed_capsule_mesh(arm_l_p0, arm_l_p1, 0.042, segs=22, rings=10)
        arm_r_v, arm_r_t = _closed_capsule_mesh(arm_r_p0, arm_r_p1, 0.042, segs=22, rings=10)

        parts = [
            (torso_v, torso_t), (head_v, head_t),
            (leg_l_v, leg_l_t), (leg_r_v, leg_r_t),
            (arm_l_v, arm_l_t), (arm_r_v, arm_r_t),
        ]
        bv, bt = _merge_parts(parts)
        return bv, bt, (arm_l_p0, arm_l_p1, arm_r_p0, arm_r_p1)

    def test_poke_through_front_and_back_detection_and_clean_clearance(self):
        from angelo_agent.cloth_visibility_math import REGION_TO_ID, audit_pose_visibility

        # Closed torso capsule at radius 0.14 from z=0.80..1.35
        bv, bt = _closed_capsule_mesh((0.0, 0.0, 0.85), (0.0, 0.0, 1.32), 0.14, segs=32, rings=14)
        v_regs = np.where(bv[:, 1] > 0.01, REGION_TO_ID["back"], REGION_TO_ID["chest"]).astype(np.int16)
        cov_mask = np.ones(len(bv), dtype=bool)

        # 1. Clean garment wrapping entire capsule at radius 0.155 (+15 mm clearance)
        gv_clean, gt_clean = _closed_capsule_mesh((0.0, 0.0, 0.84), (0.0, 0.0, 1.33), 0.155, segs=32, rings=14)
        clean_findings = audit_pose_visibility(
            bv, bt, [(gv_clean, gt_clean)],
            pose="rest", cameras=8, body_vert_regions=v_regs, covered_region_mask=cov_mask, resolution=192,
        )
        self.assertEqual(clean_findings, [])

        # 2. Front chest poke-through: push front garment vertices (-Y) 10 mm INSIDE body (r = 0.130 < 0.140)
        gv_poke = gv_clean.copy()
        front_patch = (gv_poke[:, 1] < -0.10) & (np.abs(gv_poke[:, 0]) < 0.08) & (gv_poke[:, 2] > 0.98) & (gv_poke[:, 2] < 1.22)
        gv_poke[front_patch, 1] += 0.025  # Move inward past body y=-0.14 to y=-0.13
        with tempfile.TemporaryDirectory() as tmpdir:
            poke_findings = audit_pose_visibility(
                bv, bt, [(gv_poke, gt_clean)],
                pose="arms_forward", cameras=8, body_vert_regions=v_regs, covered_region_mask=cov_mask,
                resolution=192, output_dir=tmpdir,
            )
            pokes = [f for f in poke_findings if f["kind"] == "poke_through"]
            self.assertGreater(len(pokes), 0, poke_findings)
            self.assertTrue(any(f["region"] == "chest" and f["camera"] == "FRONT" for f in pokes), pokes)
            top = pokes[0]
            self.assertGreater(top["max_depth_mm"], 3.0)
            self.assertLess(top["max_depth_mm"], 22.0)
            self.assertGreater(top["area_cm2"], 1.0)
            self.assertIsNotNone(top["image_path"])
            w, h, rgb = _decode_png_rgb(top["image_path"])
            self.assertEqual((w, h), (192, 192))
            # Red poke-through pixels (245, 45, 45) must be rendered into the diagnostic PNG!
            red_px = np.count_nonzero((rgb[:, :, 0] == 245) & (rgb[:, :, 1] == 45) & (rgb[:, :, 2] == 45))
            self.assertGreater(int(red_px), 10)

        # 3. Back poke-through: invisible from FRONT, caught from BACK!
        gv_back = gv_clean.copy()
        back_patch = (gv_back[:, 1] > 0.10) & (np.abs(gv_back[:, 0]) < 0.08) & (gv_back[:, 2] > 0.98) & (gv_back[:, 2] < 1.22)
        gv_back[back_patch, 1] -= 0.025
        back_findings = audit_pose_visibility(
            bv, bt, [(gv_back, gt_clean)],
            pose="torso_twist_l", cameras=8, body_vert_regions=v_regs, covered_region_mask=cov_mask, resolution=192,
        )
        back_pokes = [f for f in back_findings if f["kind"] == "poke_through" and f["region"] == "back"]
        self.assertGreater(len(back_pokes), 0, back_findings)
        self.assertTrue(any(f["camera"] == "BACK" for f in back_pokes), back_pokes)
        self.assertFalse(any(f["camera"] == "FRONT" for f in back_pokes), back_pokes)

        # 4. Inverted-winding body mesh still detects poke-through cleanly
        inv_findings = audit_pose_visibility(
            bv, bt[:, ::-1].copy(), [(gv_poke, gt_clean)],
            pose="arms_forward", cameras=("FRONT",), body_vert_regions=v_regs, covered_region_mask=cov_mask, resolution=192,
        )
        self.assertTrue(any(f["kind"] == "poke_through" for f in inv_findings), inv_findings)

    def test_open_gap_kimono_sleeve_detected_and_eliminated_by_undersleeve(self):
        from angelo_agent.cloth_visibility_math import REGION_TO_ID, audit_pose_visibility

        # Raised arm capsule (r=0.042, ZERO penetration with garments!)
        arm_p0, arm_p1 = (0.16, 0.0, 1.30), (0.48, 0.0, 1.56)
        arm_v, arm_t = _closed_capsule_mesh(arm_p0, arm_p1, 0.042, segs=24, rings=12)
        # Label proximal half underarm_l, distal half upper_arm_l
        arm_axis = np.array(arm_p1) - np.array(arm_p0)
        u_arm = ((arm_v - np.array(arm_p0)) @ arm_axis) / float(np.dot(arm_axis, arm_axis))
        v_regs = np.where(u_arm < 0.48, REGION_TO_ID["underarm_l"], REGION_TO_ID["upper_arm_l"]).astype(np.int16)
        cov_mask = np.ones(len(arm_v), dtype=bool)

        # Wide open kimono sleeve (solidified double-walled! r=0.115..0.145, 7+ cm clearance, ZERO penetration!)
        # Open cuff and wide under-arm vent on the underside/front-lower quadrant (110 deg slit)
        kimono_v, kimono_t = _open_tube_mesh(
            (0.14, 0.0, 1.28), (0.44, 0.0, 1.53), 0.115, 0.145, segs=24, rings=10, thicken=0.004, arc_gap_deg=110.0,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            gap_findings = audit_pose_visibility(
                arm_v, arm_t, [(kimono_v, kimono_t)],
                pose="arm_overhead", cameras=10, body_vert_regions=v_regs, covered_region_mask=cov_mask,
                resolution=192, output_dir=tmpdir,
            )
            self.assertGreater(len(gap_findings), 0, "Expected open_gap through wide kimono sleeve")
            # Every finding MUST be open_gap with max_depth_mm == 0.0 (ZERO false poke_through even with solidified sleeve!)
            for f in gap_findings:
                self.assertEqual(f["kind"], "open_gap", f)
                self.assertEqual(f["max_depth_mm"], 0.0, f)
                self.assertGreater(f["area_cm2"], 0.15, f)
                self.assertIn(f["region"], ("underarm_l", "upper_arm_l"))
            self.assertTrue(any(f["region"] == "underarm_l" for f in gap_findings), gap_findings)
            # Diagnostic PNG contains amber open-gap highlight (255, 165, 25)
            w, h, rgb = _decode_png_rgb(gap_findings[0]["image_path"])
            self.assertEqual((w, h), (192, 192))
            amber_px = np.count_nonzero((rgb[:, :, 0] == 255) & (rgb[:, :, 1] == 165) & (rgb[:, :, 2] == 25))
            self.assertGreater(int(amber_px), 10)

        # Now add a close-fitting pink under-sleeve hugging the arm (r=0.050 > 0.042, enclosing arm completely!)
        under_v, under_t = _closed_capsule_mesh((0.15, 0.0, 1.29), (0.49, 0.0, 1.57), 0.050, segs=24, rings=12)
        fixed_findings = audit_pose_visibility(
            arm_v, arm_t, [(kimono_v, kimono_t), (under_v, under_t)],
            pose="arm_overhead", cameras=10, body_vert_regions=v_regs, covered_region_mask=cov_mask, resolution=192,
        )
        self.assertEqual(fixed_findings, [], f"Close-fitting under-sleeve should eliminate all open gaps, got {fixed_findings}")

    def test_region_classification_exempt_regions_and_auto_covered_inference(self):
        from angelo_agent.cloth_refit_frame import infer_body_frame
        from angelo_agent.cloth_visibility_math import (
            BODY_REGIONS, DEFAULT_EXEMPT_REGIONS, audit_pose_visibility,
            classify_body_vertex_regions, regions_for_hit_tris,
        )

        bv, bt, _arms = self._build_torso_with_arm_body(arm_up=False)
        frame = infer_body_frame(bv, bones=None)
        v_regs = classify_body_vertex_regions(bv, frame)
        reg_names = {BODY_REGIONS[int(r)] for r in np.unique(v_regs)}
        # Head, torso, and limb regions are all identified
        self.assertTrue({"head", "chest", "back", "upper_arm_l", "upper_arm_r", "thigh_l", "thigh_r"} <= reg_names, reg_names)

        # Hit-triangle mapping helper returns sorted unique region names
        chest_tris = [i for i in range(len(bt)) if BODY_REGIONS[int(v_regs[bt[i, 0]])] == "chest"]
        self.assertGreater(len(chest_tris), 0)
        self.assertIn("chest", regions_for_hit_tris(chest_tris[:5], bt, v_regs))

        # Torso-only open-hem shirt tube (z=0.92..1.30): legs & head are uncovered, so auto-inferred
        # covered_region_mask must NOT flag bare head/legs!
        shirt_v, shirt_t = _open_tube_mesh((0.0, 0.0, 0.92), (0.0, 0.0, 1.30), 0.155, 0.155, segs=28, rings=10)
        findings = audit_pose_visibility(
            bv, bt, [(shirt_v, shirt_t)],
            pose="rest", cameras=8, body_frame=frame, body_vert_regions=v_regs,
            exempt_regions=DEFAULT_EXEMPT_REGIONS, resolution=160,
        )
        for f in findings:
            self.assertNotIn(f["region"], DEFAULT_EXEMPT_REGIONS)
            self.assertNotIn(f["region"], ("thigh_l", "thigh_r", "shin_l", "shin_r"))

        # Determinism check
        findings_2 = audit_pose_visibility(
            bv, bt, [(shirt_v, shirt_t)],
            pose="rest", cameras=8, body_frame=frame, body_vert_regions=v_regs,
            exempt_regions=DEFAULT_EXEMPT_REGIONS, resolution=160,
        )
        self.assertEqual(findings, findings_2)

        # Hem-lift open_gap: infer covered_region_mask from rest shirt (z=0.92..1.30), then lift hem to z=1.12
        # -> newly exposed abdomen skin MUST be reported as open_gap with max_depth_mm == 0.0!
        from angelo_agent.cloth_visibility_math import infer_covered_vertex_mask
        cov_rest = infer_covered_vertex_mask(
            bv, bt, [(shirt_v, shirt_t)], v_regs, cameras=8, exempt_regions=DEFAULT_EXEMPT_REGIONS,
        )
        lifted_v, lifted_t = _open_tube_mesh((0.0, 0.0, 1.12), (0.0, 0.0, 1.32), 0.155, 0.155, segs=28, rings=8)
        lift_findings = audit_pose_visibility(
            bv, bt, [(lifted_v, lifted_t)],
            pose="arm_overhead", cameras=8, body_frame=frame, body_vert_regions=v_regs,
            covered_region_mask=cov_rest, exempt_regions=DEFAULT_EXEMPT_REGIONS, resolution=160,
        )
        lift_gaps = [f for f in lift_findings if f["kind"] == "open_gap"]
        self.assertGreater(len(lift_gaps), 0, lift_findings)
        self.assertTrue(all(f["max_depth_mm"] == 0.0 for f in lift_gaps))

    def test_exempt_regions_report_poke_through_but_suppress_open_gap(self):
        """P2-7: exempt_regions suppresses open_gap ONLY; collar/neck/glove poke_through MUST always report."""
        from angelo_agent.cloth_visibility_math import (
            DEFAULT_EXEMPT_REGIONS, REGION_TO_ID, audit_pose_visibility,
        )

        # Build torso + neck + head + left hand capsules with non-overlapping clean geometry
        torso_v, torso_t = _closed_capsule_mesh((0.0, 0.0, 0.92), (0.0, 0.0, 1.20), 0.135, segs=28, rings=10)
        neck_v, neck_t = _closed_capsule_mesh((0.0, 0.0, 1.36), (0.0, 0.0, 1.44), 0.055, segs=28, rings=10)
        head_v, head_t = _closed_capsule_mesh((0.0, 0.0, 1.56), (0.0, 0.0, 1.64), 0.085, segs=20, rings=6)
        hand_v, hand_t = _closed_capsule_mesh((0.46, 0.0, 1.02), (0.56, 0.0, 0.98), 0.036, segs=20, rings=6)
        bv, bt = _merge_parts([(torso_v, torso_t), (neck_v, neck_t), (head_v, head_t), (hand_v, hand_t)])
        v_regs = np.concatenate([
            np.where(torso_v[:, 1] > 0.01, REGION_TO_ID["back"], REGION_TO_ID["chest"]),
            np.full(len(neck_v), REGION_TO_ID["neck"]),
            np.full(len(head_v), REGION_TO_ID["head"]),
            np.full(len(hand_v), REGION_TO_ID["hand_l"]),
        ]).astype(np.int16)

        # 1. Clean open-neck shirt + turtleneck collar wrapping lower neck (r=0.068 > 0.055), bare upper neck/head/hand
        shirt_v, shirt_t = _open_tube_mesh((0.0, 0.0, 0.88), (0.0, 0.0, 1.30), 0.150, 0.150, segs=28, rings=10)
        collar_v, collar_t = _open_tube_mesh((0.0, 0.0, 1.34), (0.0, 0.0, 1.41), 0.068, 0.068, segs=28, rings=8)
        clean_res = audit_pose_visibility(
            bv, bt, [(shirt_v, shirt_t), (collar_v, collar_t)],
            pose="rest", cameras=8, body_vert_regions=v_regs,
            covered_region_mask=np.ones(len(bv), dtype=bool),
            exempt_regions=DEFAULT_EXEMPT_REGIONS, resolution=192,
        )
        # Normal bare head/neck/hand open_gap MUST stay suppressed under DEFAULT_EXEMPT_REGIONS
        self.assertEqual([f for f in clean_res if f["region"] in DEFAULT_EXEMPT_REGIONS], [], clean_res)

        # 2. Collar clipping through front of neck -> MUST report poke_through on 'neck' even with DEFAULT_EXEMPT_REGIONS!
        bad_collar_v = collar_v.copy()
        front_neck = (bad_collar_v[:, 1] < -0.025) & (np.abs(bad_collar_v[:, 0]) < 0.045)
        bad_collar_v[front_neck, 1] += 0.032  # Push front collar inside neck capsule (r=0.055)
        poke_res = audit_pose_visibility(
            bv, bt, [(shirt_v, shirt_t), (bad_collar_v, collar_t)],
            pose="torso_twist_l", cameras=8, body_vert_regions=v_regs,
            covered_region_mask=np.ones(len(bv), dtype=bool),
            exempt_regions=DEFAULT_EXEMPT_REGIONS, resolution=192,
        )
        neck_pokes = [f for f in poke_res if f["kind"] == "poke_through" and f["region"] == "neck"]
        self.assertGreater(len(neck_pokes), 0, f"Expected neck poke_through even with default exempt_regions, got {poke_res}")
        self.assertGreater(neck_pokes[0]["max_depth_mm"], 3.0)
        # Head/neck/hand open_gap MUST STILL stay suppressed!
        exempt_gaps = [f for f in poke_res if f["kind"] == "open_gap" and f["region"] in DEFAULT_EXEMPT_REGIONS]
        self.assertEqual(exempt_gaps, [], exempt_gaps)

        # 3. Glove / 3D penetration on hand_l (also in DEFAULT_EXEMPT_REGIONS) MUST report poke_through!
        tri_pen = np.zeros(len(bt), dtype=np.float64)
        hand_tris = v_regs[bt[:, 0]] == REGION_TO_ID["hand_l"]
        tri_pen[hand_tris] = 0.008  # 8 mm glove penetration
        glove_res = audit_pose_visibility(
            bv, bt, [(shirt_v, shirt_t), (collar_v, collar_t)],
            pose="arms_forward", cameras=("FRONT",), body_vert_regions=v_regs,
            covered_region_mask=np.ones(len(bv), dtype=bool),
            exempt_regions=DEFAULT_EXEMPT_REGIONS, body_tri_pen_m=tri_pen, resolution=192,
        )
        hand_pokes = [f for f in glove_res if f["kind"] == "poke_through" and f["region"] == "hand_l"]
        self.assertGreater(len(hand_pokes), 0, glove_res)
        self.assertAlmostEqual(hand_pokes[0]["max_depth_mm"], 8.0, places=1)

    def test_diagnostic_output_refuses_symlinks_forbidden_roots_and_escapes(self):
        """P2-8: Diagnostic PNG writes must enforce v300_path_guard (forbid symlinks, private roots, escapes)."""
        from angelo_agent import v300_path_guard as pg
        from angelo_agent.cloth_visibility_math import REGION_TO_ID, audit_pose_visibility, write_png_rgb
        from angelo_agent.refusal_codes import RefusalError

        bv, bt = _closed_capsule_mesh((0.0, 0.0, 0.85), (0.0, 0.0, 1.32), 0.14, segs=24, rings=10)
        v_regs = np.full(len(bv), REGION_TO_ID["chest"], dtype=np.int16)
        cov_mask = np.ones(len(bv), dtype=bool)
        gv, gt = _closed_capsule_mesh((0.0, 0.0, 0.84), (0.0, 0.0, 1.33), 0.155, segs=24, rings=10)
        front_patch = (gv[:, 1] < -0.10) & (np.abs(gv[:, 0]) < 0.08) & (gv[:, 2] > 0.98) & (gv[:, 2] < 1.22)
        gv[front_patch, 1] += 0.025
        tiny_rgb = np.zeros((4, 4, 3), dtype=np.uint8)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real_dir = root / "real_out"
            real_dir.mkdir()

            # 1. Forbidden private profile directories are refused on both audit_pose_visibility and write_png_rgb
            for bad_name in ("codex-profile", "claude-profile"):
                bad_dir = root / bad_name / "diag"
                with self.assertRaises(RefusalError) as ctx:
                    audit_pose_visibility(
                        bv, bt, [(gv, gt)], pose="rest", cameras=("FRONT",),
                        body_vert_regions=v_regs, covered_region_mask=cov_mask,
                        resolution=64, output_dir=str(bad_dir),
                    )
                self.assertEqual(ctx.exception.code, "READ_ONLY")
                self.assertFalse(bad_dir.exists())
                with self.assertRaises(RefusalError):
                    write_png_rgb(str(bad_dir / "test.png"), tiny_rgb)

            # 2. NUL byte in output_dir refused
            with self.assertRaises(RefusalError):
                audit_pose_visibility(
                    bv, bt, [(gv, gt)], pose="rest", cameras=("FRONT",),
                    body_vert_regions=v_regs, covered_region_mask=cov_mask,
                    resolution=64, output_dir=str(real_dir) + "\0evil",
                )

            # 3. Server confinement refuses escape outside job_dir, allows inside job_dir
            job_dir = root / "job"
            job_dir.mkdir()
            with pg.server_confinement(job_dir):
                with self.assertRaises(RefusalError) as ctx:
                    audit_pose_visibility(
                        bv, bt, [(gv, gt)], pose="rest", cameras=("FRONT",),
                        body_vert_regions=v_regs, covered_region_mask=cov_mask,
                        resolution=64, output_dir=str(root / "escape_dir"),
                    )
                self.assertEqual(ctx.exception.code, "READ_ONLY")
                inside = job_dir / "diag_ok"
                ok_res = audit_pose_visibility(
                    bv, bt, [(gv, gt)], pose="../../escape_pose", cameras=("FRONT",),
                    body_vert_regions=v_regs, covered_region_mask=cov_mask,
                    resolution=96, output_dir=str(inside),
                )
                self.assertGreater(len(ok_res), 0)
                img_p = Path(ok_res[0]["image_path"]).resolve()
                self.assertTrue(img_p.is_file())
                self.assertEqual(img_p.parent, inside.resolve())

            # 4. Symlink directory, ancestor symlink, and pre-planted symlink PNG file are refused
            sym_dir = root / "sym_out"
            try:
                sym_dir.symlink_to(real_dir, target_is_directory=True)
            except (OSError, NotImplementedError):
                sym_dir = None
            if sym_dir is not None:
                with self.assertRaises(RefusalError) as ctx:
                    audit_pose_visibility(
                        bv, bt, [(gv, gt)], pose="rest", cameras=("FRONT",),
                        body_vert_regions=v_regs, covered_region_mask=cov_mask,
                        resolution=64, output_dir=str(sym_dir),
                    )
                self.assertEqual(ctx.exception.code, "READ_ONLY")
                with self.assertRaises(RefusalError):
                    audit_pose_visibility(
                        bv, bt, [(gv, gt)], pose="rest", cameras=("FRONT",),
                        body_vert_regions=v_regs, covered_region_mask=cov_mask,
                        resolution=64, output_dir=str(sym_dir / "nested"),
                    )
                victim = root / "victim.png"
                victim.write_bytes(b"KEEP_ME")
                planted = real_dir / "rest_FRONT.png"
                planted.symlink_to(victim)
                with self.assertRaises(RefusalError):
                    audit_pose_visibility(
                        bv, bt, [(gv, gt)], pose="rest", cameras=("FRONT",),
                        body_vert_regions=v_regs, covered_region_mask=cov_mask,
                        resolution=96, output_dir=str(real_dir),
                    )
                self.assertEqual(victim.read_bytes(), b"KEEP_ME")
                with self.assertRaises(RefusalError):
                    write_png_rgb(str(planted), tiny_rgb)
                self.assertEqual(victim.read_bytes(), b"KEEP_ME")

    def test_rom_check_pose_verification_missing_bones_no_armature_and_blend_rel_path(self):
        """P2-6 & P2-8: run_clothing_rom_check tracks poses_requested/applied/skipped, sets verified/clean, and expands //."""
        from angelo_agent.cloth_visibility_math import REGION_TO_ID
        from angelo_agent.refusal_codes import RefusalError

        bv, bt = _closed_capsule_mesh((0.0, 0.0, 0.85), (0.0, 0.0, 1.32), 0.14, segs=18, rings=8)
        gv, gt = _closed_capsule_mesh((0.0, 0.0, 0.84), (0.0, 0.0, 1.33), 0.155, segs=18, rings=8)
        v_regs = np.full(len(bv), REGION_TO_ID["chest"], dtype=np.int16)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            blend_file = root / "hero.blend"

            def _fake_abspath(p):
                s = str(p)
                if s.startswith("//"):
                    return str(Path(fake_bpy.data.filepath).parent / s[2:]) if fake_bpy.data.filepath else ""
                return s

            fake_bpy = types.ModuleType("bpy")
            fake_bpy.types = SimpleNamespace(Operator=object)
            fake_bpy.props = SimpleNamespace(
                StringProperty=lambda **kw: None,
                EnumProperty=lambda **kw: None,
                IntProperty=lambda **kw: None,
            )
            fake_bpy.utils = SimpleNamespace(register_class=lambda c: None, unregister_class=lambda c: None)
            fake_bpy.path = SimpleNamespace(abspath=_fake_abspath)
            fake_bpy.data = SimpleNamespace(filepath=str(blend_file))
            fake_bpy.context = SimpleNamespace(scene=SimpleNamespace(), view_layer=SimpleNamespace(update=lambda: None, depsgraph=None))

            fake_card = types.ModuleType("angelo_agent.card_scene")
            fake_card.Refused = type("Refused", (Exception,), {})

            class _FakeMat:
                def to_3x3(self):
                    return self

                def copy(self):
                    return self

            body_obj = SimpleNamespace(
                name="HeroBody", type="MESH", matrix_world=None,
                data=SimpleNamespace(vertices=[object()] * len(bv), polygons=[object()] * len(bt)),
            )
            garment_obj = SimpleNamespace(
                name="CleanShirt", type="MESH", matrix_world=None,
                data=SimpleNamespace(vertices=[object()] * len(gv), polygons=[object()] * len(gt)),
            )
            fake_surf = {"verts_np": bv, "tris_np": bt, "bvh": None, "nbvh": None, "hidden_tris": set()}

            def _make_arm(bone_names):
                pbs = [SimpleNamespace(name=n, matrix=_FakeMat()) for n in bone_names]
                return SimpleNamespace(name="HeroRig", type="ARMATURE", pose=SimpleNamespace(bones=pbs))

            import angelo_agent as pkg

            prev_mod = sys.modules.get("angelo_agent.cloth_visibility_audit")
            had_attr = hasattr(pkg, "cloth_visibility_audit")
            prev_attr = getattr(pkg, "cloth_visibility_audit", None)
            with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "angelo_agent.card_scene": fake_card}):
                sys.modules.pop("angelo_agent.cloth_visibility_audit", None)
                if hasattr(pkg, "cloth_visibility_audit"):
                    delattr(pkg, "cloth_visibility_audit")
                audit_mod = importlib.import_module("angelo_agent.cloth_visibility_audit")
                try:
                    # P2-8: // expansion in _resolve_output_dir (saved vs unsaved .blend)
                    resolved = audit_mod._resolve_output_dir("//diag_rel")
                    self.assertEqual(Path(resolved), (root / "diag_rel").resolve())
                    fake_bpy.data.filepath = ""
                    with self.assertRaises(RefusalError) as ctx:
                        audit_mod._resolve_output_dir("//diag_rel")
                    self.assertEqual(ctx.exception.code, "VALIDATION")
                    fake_bpy.data.filepath = str(blend_file)

                    common_patches = [
                        mock.patch.object(audit_mod, "check_mesh_finite_coords"),
                        mock.patch.object(audit_mod, "check_invertible_matrix"),
                        mock.patch.object(audit_mod, "check_armature_rest_matrices"),
                        mock.patch.object(audit_mod, "eval_body_rest_world", return_value=(bv, None, bt, None)),
                        mock.patch.object(audit_mod, "armature_bones_world", return_value=[]),
                        mock.patch.object(audit_mod, "classify_body_vertex_regions", return_value=v_regs),
                        mock.patch.object(audit_mod, "snapshot_pose", return_value=({}, None)),
                        mock.patch.object(audit_mod, "restore_pose"),
                        mock.patch.object(audit_mod, "muted_pose_constraints", side_effect=lambda *a, **k: contextlib.nullcontext()),
                        mock.patch.object(audit_mod, "muted_body_masks", side_effect=lambda *a, **k: contextlib.nullcontext([])),
                        mock.patch.object(audit_mod, "eval_world_surface", return_value=fake_surf),
                        mock.patch.object(audit_mod, "close_world_surface"),
                        mock.patch.object(audit_mod, "eval_garment_world", return_value=(gv, gt)),
                    ]
                    with contextlib.ExitStack() as stack:
                        for p in common_patches:
                            stack.enter_context(p)

                        # 1. No armature -> verified=False, clean=False, all poses skipped with reason="no_armature"
                        with mock.patch.object(audit_mod, "find_body_armature", return_value=None), \
                                mock.patch.object(audit_mod, "infer_body_frame", return_value=SimpleNamespace(bone_roles={}, orient=None)):
                            res_no_arm = audit_mod.run_clothing_rom_check(
                                [garment_obj], body_obj, None,
                                pose_profile="PRE_SIM_SCREEN", cameras=4, resolution=64,
                            )
                        self.assertFalse(res_no_arm["verified"])
                        self.assertFalse(res_no_arm["clean"])
                        self.assertEqual(res_no_arm["total_findings"], 0)
                        self.assertEqual(res_no_arm["poses_requested"], ["arms_raised", "cross_body_reach", "seated_chair"])
                        self.assertEqual(res_no_arm["poses_applied"], [])
                        self.assertEqual(res_no_arm["poses_skipped"], [
                            {"pose": "arms_raised", "reason": "no_armature"},
                            {"pose": "cross_body_reach", "reason": "no_armature"},
                            {"pose": "seated_chair", "reason": "no_armature"},
                        ])

                        # 2. Rig missing arm bones (has chest/thighs only; cross_body_reach still falls back to chest in apply)
                        partial_roles = {"chest": "chest", "thigh_l": "thigh.L", "thigh_r": "thigh.R"}
                        arm_partial = _make_arm(["chest", "thigh.L", "thigh.R"])

                        def _apply_partial(_arm, roles, pid, _saved, orient=None):
                            if pid == "arms_raised":
                                return None, None, {}
                            if pid == "cross_body_reach":
                                return "chest", "q_chest", {"chest": ("chest", "q_chest")}
                            return "thigh.L", "q_tl", {"thigh_l": ("thigh.L", "q_tl"), "thigh_r": ("thigh.R", "q_tr")}

                        with mock.patch.object(audit_mod, "infer_body_frame", return_value=SimpleNamespace(bone_roles=partial_roles, orient=None)), \
                                mock.patch.object(audit_mod, "apply_pose_definition_full", side_effect=_apply_partial), \
                                mock.patch.object(audit_mod, "verify_pose_applied", return_value=True):
                            res_missing = audit_mod.run_clothing_rom_check(
                                [garment_obj], body_obj, arm_partial,
                                pose_profile="PRE_SIM_SCREEN", cameras=4, resolution=64,
                            )
                        self.assertFalse(res_missing["verified"])
                        self.assertFalse(res_missing["clean"])
                        self.assertEqual(res_missing["poses_applied"], ["seated_chair"])
                        self.assertEqual(res_missing["poses_skipped"], [
                            {"pose": "arms_raised", "reason": "missing_bones"},
                            {"pose": "cross_body_reach", "reason": "missing_bones"},
                        ])

                        # 3. Locked/driven rig (verify_pose_applied fails on upper_arm.L)
                        full_roles = {
                            "upper_arm_l": "upper_arm.L", "upper_arm_r": "upper_arm.R",
                            "thigh_l": "thigh.L", "thigh_r": "thigh.R",
                        }
                        arm_full = _make_arm(list(full_roles.values()))

                        def _apply_full(_arm, roles, pid, _saved, orient=None):
                            if pid == "seated_chair":
                                return "thigh.L", "q_tl", {"thigh_l": ("thigh.L", "q_tl"), "thigh_r": ("thigh.R", "q_tr")}
                            if pid == "cross_body_reach":
                                return "upper_arm.L", "q_ul", {"upper_arm_l": ("upper_arm.L", "q_ul")}
                            return "upper_arm.L", "q_ul", {
                                "upper_arm_l": ("upper_arm.L", "q_ul"), "upper_arm_r": ("upper_arm.R", "q_ur"),
                            }

                        with mock.patch.object(audit_mod, "infer_body_frame", return_value=SimpleNamespace(bone_roles=full_roles, orient=None)), \
                                mock.patch.object(audit_mod, "apply_pose_definition_full", side_effect=_apply_full), \
                                mock.patch.object(audit_mod, "verify_pose_applied", side_effect=lambda _a, bn, _rm, _q: bn != "upper_arm.L"):
                            res_locked = audit_mod.run_clothing_rom_check(
                                [garment_obj], body_obj, arm_full,
                                pose_profile="PRE_SIM_SCREEN", cameras=4, resolution=64,
                            )
                        self.assertFalse(res_locked["verified"])
                        self.assertFalse(res_locked["clean"])
                        self.assertEqual(res_locked["poses_applied"], ["seated_chair"])
                        self.assertEqual(res_locked["poses_skipped"], [
                            {"pose": "arms_raised", "reason": "pose_not_applied"},
                            {"pose": "cross_body_reach", "reason": "pose_not_applied"},
                        ])
                        self.assertEqual(res_locked["unverified_poses"], ["arms_raised", "cross_body_reach"])

                        # 4. Complete unlocked rig with clean garment -> verified=True, clean=True
                        with mock.patch.object(audit_mod, "infer_body_frame", return_value=SimpleNamespace(bone_roles=full_roles, orient=None)), \
                                mock.patch.object(audit_mod, "apply_pose_definition_full", side_effect=_apply_full), \
                                mock.patch.object(audit_mod, "verify_pose_applied", return_value=True):
                            res_ok = audit_mod.run_clothing_rom_check(
                                [garment_obj], body_obj, arm_full,
                                pose_profile="PRE_SIM_SCREEN", cameras=4, resolution=64,
                            )
                        self.assertTrue(res_ok["verified"])
                        self.assertTrue(res_ok["clean"])
                        self.assertEqual(res_ok["poses_skipped"], [])
                        self.assertEqual(res_ok["poses_applied"], res_ok["poses_requested"])
                finally:
                    sys.modules.pop("angelo_agent.cloth_visibility_audit", None)
                    if prev_mod is not None:
                        sys.modules["angelo_agent.cloth_visibility_audit"] = prev_mod
                    if had_attr:
                        setattr(pkg, "cloth_visibility_audit", prev_attr)
                    elif hasattr(pkg, "cloth_visibility_audit"):
                        delattr(pkg, "cloth_visibility_audit")

    def test_triangle_regions_winding_invariant_and_lr_symmetric(self):
        if np is None:
            required_skip("numpy required")
        from angelo_agent.cloth_visibility_math import _triangle_regions

        r = pose_spec.REGION_TO_ID
        v_regs = np.array([
            r["chest"], r["shoulder_l"], r["underarm_l"],
            r["chest"], r["shoulder_r"], r["underarm_r"],
        ], dtype=np.int16)
        # All 6 vertex permutations of a 3-way tie triangle must yield identical core-first region ('chest')
        # and match between left and right mirrored triangles regardless of winding order.
        perms = np.array([
            [0, 1, 2], [0, 2, 1], [1, 0, 2], [1, 2, 0], [2, 0, 1], [2, 1, 0],
            [3, 4, 5], [3, 5, 4], [4, 3, 5], [4, 5, 3], [5, 3, 4], [5, 4, 3],
        ], dtype=np.int32)
        got = _triangle_regions(perms, v_regs)
        self.assertTrue(np.all(got == r["chest"]), got.tolist())
        # Majority vote must win regardless of which slot holds the minority vertex.
        maj_tris = np.array([
            [0, 2, 2], [2, 0, 2], [2, 2, 0],
            [3, 5, 5], [5, 3, 5], [5, 5, 3],
        ], dtype=np.int32)
        maj = _triangle_regions(maj_tris, v_regs)
        self.assertEqual(maj[:3].tolist(), [r["underarm_l"]] * 3)
        self.assertEqual(maj[3:].tolist(), [r["underarm_r"]] * 3)


if __name__ == "__main__":
    unittest.main()
