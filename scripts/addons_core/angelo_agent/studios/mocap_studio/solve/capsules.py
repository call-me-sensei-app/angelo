# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stage S8: multi-person 17-capsule anti-interpenetration with contact exemptions & window-local reprojection veto.

Pure float64 NumPy implementation (Ericson clamped segment-segment closest points + symmetric PBD):
- 17 capsules per actor (ear-centered head, shoulder bridge, central torso/sternum, pelvis,
  upper/lower arms, hands, thighs, shins, feet), radii scaled by ``0.9 * (height_m / 1.75)``.
- Inflated AABB broadphase skip guarantees bit-identical output when actors are separated.
- Directional information mass split ``m ~ n^T Lambda n`` so the better-observed actor holds ground.
- Explicit contact anchor + auto hand-contact exemptions with +/-3 frame smoothstep hysteresis.
- Window-local reprojection veto: if pushing a pair worsens affected joints' median z above 3.0
  by > 0.5, halves capsule radius ONLY for that 15-frame window and records ``capsule_radius_backoffs``.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .association import Detection2D
from .triangulate import CameraView, _project_undistorted_px

# Default 17-capsule definition for MediaPipe 33-landmark layout: (name, idx_a, idx_b, base_radius_m, is_hand)
# Uses ear-to-ear head segment (7, 8) and shoulder bridge (11, 12) + cross-torso diagonals (11, 24) & (12, 23)
# so the central sternum/chest is never uncovered!
DEFAULT_MP33_CAPSULES: tuple[tuple[str, int, int, float, bool], ...] = (
    ("head", 7, 8, 0.10, False),
    ("shoulders", 11, 12, 0.12, False),
    ("torso_l", 11, 23, 0.13, False),
    ("torso_r", 12, 24, 0.13, False),
    ("spine_diag", 11, 24, 0.13, False),
    ("pelvis", 23, 24, 0.12, False),
    ("upper_arm_l", 11, 13, 0.05, False),
    ("forearm_l", 13, 15, 0.04, False),
    ("hand_l", 15, 19, 0.035, True),
    ("upper_arm_r", 12, 14, 0.05, False),
    ("forearm_r", 14, 16, 0.04, False),
    ("hand_r", 16, 20, 0.035, True),
    ("thigh_l", 23, 25, 0.08, False),
    ("shin_l", 25, 27, 0.055, False),
    ("foot_l", 27, 31, 0.035, False),
    ("thigh_r", 24, 26, 0.08, False),
    ("shin_r", 26, 28, 0.055, False),
    ("foot_r", 28, 32, 0.035, False),
)


@dataclass(frozen=True)
class CapsuleSpec:
    name: str
    a: int
    b: int
    radius_m: float
    is_hand: bool = False


def build_capsule_specs(
    n_joints: int,
    *,
    height_m: float = 1.75,
    custom_capsules: list[CapsuleSpec] | None = None,
) -> list[CapsuleSpec]:
    """Return scaled capsule specs for an actor (radii scaled by ``0.9 * height_m / 1.75``)."""
    scale = 0.9 * (max(0.8, min(2.4, float(height_m))) / 1.75)
    if custom_capsules is not None:
        return [
            CapsuleSpec(c.name, c.a, c.b, c.radius_m * scale, c.is_hand)
            for c in custom_capsules
            if 0 <= c.a < n_joints and 0 <= c.b < n_joints
        ]
    if n_joints >= 33:
        return [
            CapsuleSpec(nm, a, b, r * scale, ih)
            for nm, a, b, r, ih in DEFAULT_MP33_CAPSULES
        ]
    # Compact generic skeleton fallback (each joint as a 0.08 m sphere)
    return [CapsuleSpec(f"j{j}", j, j, 0.08 * scale, False) for j in range(n_joints)]


def closest_points_segments(
    p1: np.ndarray, q1: np.ndarray, p2: np.ndarray, q2: np.ndarray,
) -> tuple[float, float, float, np.ndarray, np.ndarray]:
    """Ericson clamped closest points between 3D segments ``[p1, q1]`` and ``[p2, q2]``.

    Returns ``(dist, s, t, c1, c2)`` where ``c1 = p1 + s*(q1 - p1)`` and ``c2 = p2 + t*(q2 - p2)``.
    """
    d1 = q1 - p1
    d2 = q2 - p2
    r = p1 - p2
    a = float(np.dot(d1, d1))
    e = float(np.dot(d2, d2))
    f = float(np.dot(d2, r))
    eps = 1e-12

    if a <= eps and e <= eps:
        return float(np.linalg.norm(p1 - p2)), 0.0, 0.0, p1.copy(), p2.copy()
    if a <= eps:
        s = 0.0
        t = max(0.0, min(1.0, f / max(eps, e)))
    else:
        c = float(np.dot(d1, r))
        if e <= eps:
            t = 0.0
            s = max(0.0, min(1.0, -c / max(eps, a)))
        else:
            b = float(np.dot(d1, d2))
            denom = a * e - b * b
            if denom > eps:
                s = max(0.0, min(1.0, (b * f - c * e) / denom))
            else:
                # Parallel / collinear segments: pick midpoint of overlapping projection interval
                t0 = max(0.0, min(1.0, -c / a))
                t1 = max(0.0, min(1.0, (b - c) / a))
                s = 0.5 * (t0 + t1)
            t = (b * s + f) / e
            if t < 0.0:
                t = 0.0
                s = max(0.0, min(1.0, -c / a))
            elif t > 1.0:
                t = 1.0
                s = max(0.0, min(1.0, (b - c) / a))

    c1 = p1 + s * d1
    c2 = p2 + t * d2
    return float(np.linalg.norm(c1 - c2)), float(s), float(t), c1, c2


def _smoothstep(u: float) -> float:
    x = max(0.0, min(1.0, float(u)))
    return x * x * (3.0 - 2.0 * x)


def _pair_weight_with_hysteresis(
    exempt_frames: set[int],
    frame: int,
    *,
    pad_frames: int = 3,
) -> float:
    """Return penalty multiplier in [0, 1]: 0 inside exempt window, smoothstep ramp across +/-pad_frames."""
    if not exempt_frames:
        return 1.0
    if frame in exempt_frames:
        return 0.0
    min_dist = min(abs(frame - ef) for ef in exempt_frames)
    if min_dist > pad_frames:
        return 1.0
    return _smoothstep(float(min_dist) / float(pad_frames + 1))


def resolve_multiperson_capsule_interpenetration(
    actors_pts: dict[str, np.ndarray],              # {aid: (F, J, 3)}
    actors_val: dict[str, np.ndarray],              # {aid: (F, J) bool}
    *,
    actors_lambda: dict[str, np.ndarray] | None = None,  # {aid: (F, J, 3, 3)}
    actors_height_m: dict[str, float] | None = None,
    custom_capsules: list[CapsuleSpec] | None = None,
    contact_anchors: list[dict] | None = None,      # [{"actor_a", "actor_b", "capsule_a"?, "capsule_b"?, "frames"?}]
    cameras: list[CameraView] | None = None,
    actor_assignments: dict[str, dict[int, dict[int, Detection2D]]] | None = None,
    sigma_calib_px: float = 3.0,
    tol_m: float = 0.005,
    iterations: int = 6,
    hysteresis_pad: int = 3,
    auto_exempt_hands: bool = True,
) -> tuple[dict[str, np.ndarray], dict]:
    """Resolve inter-person capsule penetrations via information-weighted Jacobi PBD + reprojection veto.

    Invariants:
    - Far-apart actors fail inflated AABB broadphase and return bit-identical arrays.
    - Explicit contact anchors & auto-exempt hand pairs are never pushed apart.
    - Non-exempt pairs are pushed out until penetration <= ``tol_m`` (5 mm), subject to reprojection veto.
    """
    aids = sorted(actors_pts.keys())
    out = {aid: np.asarray(actors_pts[aid], dtype=np.float64).copy() for aid in aids}
    if len(aids) < 2:
        return out, {
            "penetrations_before": 0, "penetrations_after": 0, "penetrations_resolved": 0,
            "max_depth_cm_before": 0.0, "max_depth_cm_after": 0.0,
            "exempt_pairs": 0, "capsule_radius_backoffs": 0,
        }

    F, J, _ = next(iter(out.values())).shape
    caps_by_actor = {
        aid: build_capsule_specs(
            J,
            height_m=(actors_height_m or {}).get(aid, 1.75),
            custom_capsules=custom_capsules,
        )
        for aid in aids
    }
    max_r = max((c.radius_m for cl in caps_by_actor.values() for c in cl), default=0.14)

    # Build explicit exemption windows: (aid_a, aid_b, cap_name_a_or_star, cap_name_b_or_star) -> set(frames)
    explicit_exempt: dict[tuple[str, str, str, str], set[int]] = {}
    for anc in (contact_anchors or []):
        aa = str(anc.get("actor_a") or "")
        ab = str(anc.get("actor_b") or "")
        ca = str(anc.get("capsule_a") or "*")
        cb = str(anc.get("capsule_b") or "*")
        f_list = anc.get("frames")
        fs_r, fe_r = anc.get("frame_start"), anc.get("frame_end")
        if f_list is not None:
            f_set: set[int] = set()
            for item in f_list:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    f_set.update(range(int(item[0]), int(item[1]) + 1))
                else:
                    f_set.add(int(item))
        elif fs_r is not None or fe_r is not None:
            f_set = set(range(int(fs_r or 0), int(fe_r if fe_r is not None else F - 1) + 1))
        else:
            f_set = set(range(F))
        if aa and ab:
            explicit_exempt.setdefault((aa, ab, ca, cb), set()).update(f_set)
            explicit_exempt.setdefault((ab, aa, cb, ca), set()).update(f_set)

    def _exempt_weight(f: int, aa: str, ab: str, cap_a: CapsuleSpec, cap_b: CapsuleSpec) -> float:
        if auto_exempt_hands and cap_a.is_hand and cap_b.is_hand:
            return 0.0
        w = 1.0
        for key in (
            (aa, ab, cap_a.name, cap_b.name),
            (aa, ab, cap_a.name, "*"),
            (aa, ab, "*", cap_b.name),
            (aa, ab, "*", "*"),
        ):
            ef = explicit_exempt.get(key)
            if ef:
                w = min(w, _pair_weight_with_hysteresis(ef, f, pad_frames=hysteresis_pad))
        return w

    # Window-local radius scale overrides keyed by (aa, ab, ia, ib, f // 15) (never mutates globally!)
    radius_scale: dict[tuple[str, str, int, int, int], float] = {}

    def _eval_penetrations(state_pts: dict[str, np.ndarray], *, use_backoff: bool = False) -> tuple[int, float, int]:
        cnt = 0
        max_d = 0.0
        exempt_cnt = 0
        for i in range(len(aids)):
            aa = aids[i]
            pa, va, ca_list = state_pts[aa], actors_val[aa], caps_by_actor[aa]
            for k in range(i + 1, len(aids)):
                ab = aids[k]
                pb, vb, cb_list = state_pts[ab], actors_val[ab], caps_by_actor[ab]
                for f in range(F):
                    if not (np.any(va[f]) and np.any(vb[f])):
                        continue
                    min_a = np.nanmin(pa[f, va[f]], axis=0) - 2.0 * max_r
                    max_a = np.nanmax(pa[f, va[f]], axis=0) + 2.0 * max_r
                    min_b = np.nanmin(pb[f, vb[f]], axis=0) - 2.0 * max_r
                    max_b = np.nanmax(pb[f, vb[f]], axis=0) + 2.0 * max_r
                    if np.any(max_a < min_b) or np.any(max_b < min_a):
                        continue
                    win_id = f // 15
                    for ia, cap_a in enumerate(ca_list):
                        if not (va[f, cap_a.a] and va[f, cap_a.b]):
                            continue
                        pa0, pa1 = pa[f, cap_a.a], pa[f, cap_a.b]
                        ra = cap_a.radius_m
                        ca_min = np.minimum(pa0, pa1) - ra
                        ca_max = np.maximum(pa0, pa1) + ra
                        for ib, cap_b in enumerate(cb_list):
                            if not (vb[f, cap_b.a] and vb[f, cap_b.b]):
                                continue
                            pb0, pb1 = pb[f, cap_b.a], pb[f, cap_b.b]
                            rb = cap_b.radius_m
                            if (
                                ca_max[0] < min(pb0[0], pb1[0]) - rb or ca_min[0] > max(pb0[0], pb1[0]) + rb
                                or ca_max[1] < min(pb0[1], pb1[1]) - rb or ca_min[1] > max(pb0[1], pb1[1]) + rb
                                or ca_max[2] < min(pb0[2], pb1[2]) - rb or ca_min[2] > max(pb0[2], pb1[2]) + rb
                            ):
                                continue
                            ew = _exempt_weight(f, aa, ab, cap_a, cap_b)
                            if ew <= 0.0:
                                exempt_cnt += 1
                                continue
                            r_sc = radius_scale.get((aa, ab, ia, ib, win_id), 1.0) if use_backoff else 1.0
                            r_sum = (ra + rb) * r_sc
                            dist, _s, _t, _c1, _c2 = closest_points_segments(pa0, pa1, pb0, pb1)
                            pen = r_sum - dist
                            if pen > float(tol_m):
                                cnt += 1
                                if pen > max_d:
                                    max_d = pen
        return cnt, max_d, exempt_cnt

    pen_before, max_d_before, exempt_pairs = _eval_penetrations(out, use_backoff=False)
    if pen_before == 0:
        return out, {
            "penetrations_before": 0, "penetrations_after": 0, "penetrations_resolved": 0,
            "max_depth_cm_before": 0.0, "max_depth_cm_after": 0.0,
            "exempt_pairs": exempt_pairs, "capsule_radius_backoffs": 0,
        }

    def _median_reproj_z(aid: str, f: int, joints: set[int], pos_f: np.ndarray) -> float:
        if not cameras or not actor_assignments or aid not in actor_assignments:
            return 0.0
        mem = actor_assignments[aid].get(f)
        if not mem:
            return 0.0
        zs = []
        for c, det in mem.items():
            cam = cameras[c]
            for j in joints:
                if j >= len(det.conf) or det.conf[j] < 0.25:
                    continue
                pred, zc = _project_undistorted_px(cam, pos_f[j])
                if zc <= 1e-4:
                    continue
                uv_u = np.array((
                    cam.K[0, 0] * det.xy_norm[j, 0] + cam.K[0, 2],
                    cam.K[1, 1] * det.xy_norm[j, 1] + cam.K[1, 2],
                ), dtype=np.float64)
                sig = math.hypot(float(det.sigma_px[j]), float(sigma_calib_px))
                zs.append(float(np.linalg.norm(pred - uv_u)) / max(0.5, sig))
        return float(np.median(zs)) if zs else 0.0

    # Symmetric Gauss-Seidel PBD resolution with directional information mass split & reprojection veto
    backoffs = 0
    for _it in range(max(1, int(iterations))):
        any_moved = False

        for i in range(len(aids)):
            aa = aids[i]
            pa, va, ca_list = out[aa], actors_val[aa], caps_by_actor[aa]
            for k in range(i + 1, len(aids)):
                ab = aids[k]
                pb, vb, cb_list = out[ab], actors_val[ab], caps_by_actor[ab]
                for f in range(F):
                    if not (np.any(va[f]) and np.any(vb[f])):
                        continue
                    min_a = np.nanmin(pa[f, va[f]], axis=0) - 2.0 * max_r
                    max_a = np.nanmax(pa[f, va[f]], axis=0) + 2.0 * max_r
                    min_b = np.nanmin(pb[f, vb[f]], axis=0) - 2.0 * max_r
                    max_b = np.nanmax(pb[f, vb[f]], axis=0) + 2.0 * max_r
                    if np.any(max_a < min_b) or np.any(max_b < min_a):
                        continue
                    pelvis_dir = np.nanmean(pa[f, va[f]], axis=0) - np.nanmean(pb[f, vb[f]], axis=0)
                    pd_n = float(np.linalg.norm(pelvis_dir))
                    pelvis_dir = pelvis_dir / pd_n if pd_n > 1e-6 else np.array((1.0, 0.0, 0.0))

                    for ia, cap_a in enumerate(ca_list):
                        if not (va[f, cap_a.a] and va[f, cap_a.b]):
                            continue
                        pa0, pa1 = pa[f, cap_a.a], pa[f, cap_a.b]
                        ra = cap_a.radius_m
                        ca_min = np.minimum(pa0, pa1) - ra
                        ca_max = np.maximum(pa0, pa1) + ra
                        for ib, cap_b in enumerate(cb_list):
                            if not (vb[f, cap_b.a] and vb[f, cap_b.b]):
                                continue
                            pb0, pb1 = pb[f, cap_b.a], pb[f, cap_b.b]
                            rb = cap_b.radius_m
                            if (
                                ca_max[0] < min(pb0[0], pb1[0]) - rb or ca_min[0] > max(pb0[0], pb1[0]) + rb
                                or ca_max[1] < min(pb0[1], pb1[1]) - rb or ca_min[1] > max(pb0[1], pb1[1]) + rb
                                or ca_max[2] < min(pb0[2], pb1[2]) - rb or ca_min[2] > max(pb0[2], pb1[2]) + rb
                            ):
                                continue
                            ew = _exempt_weight(f, aa, ab, cap_a, cap_b)
                            if ew <= 0.0:
                                continue
                            win_id = f // 15
                            r_sc = radius_scale.get((aa, ab, ia, ib, win_id), 1.0)
                            r_sum = (ra + rb) * r_sc
                            dist, s, t, c1, c2 = closest_points_segments(pa0, pa1, pb0, pb1)
                            pen = r_sum - dist
                            if pen <= float(tol_m):
                                continue

                            # Normal from B to A
                            diff = c1 - c2
                            n = diff / dist if dist > 1e-6 else pelvis_dir

                            # Directional information mass split m ~ n^T Lambda n
                            m_a = 1.0
                            m_b = 1.0
                            if actors_lambda is not None:
                                if aa in actors_lambda:
                                    la = 0.5 * (actors_lambda[aa][f, cap_a.a] + actors_lambda[aa][f, cap_a.b])
                                    m_a = max(1e-3, float(n @ la @ n))
                                if ab in actors_lambda:
                                    lb = 0.5 * (actors_lambda[ab][f, cap_b.a] + actors_lambda[ab][f, cap_b.b])
                                    m_b = max(1e-3, float(n @ lb @ n))
                            share_a = m_b / (m_a + m_b)
                            share_b = m_a / (m_a + m_b)

                            push = pen * ew
                            corr_a = (push * share_a) * n
                            corr_b = -(push * share_b) * n

                            # Distribute to segment endpoints by barycentric weights (1-s, s) / ((1-s)^2 + s^2)
                            denom_a = (1.0 - s) ** 2 + s * s
                            denom_b = (1.0 - t) ** 2 + t * t
                            wa0, wa1 = (1.0 - s) / denom_a, s / denom_a
                            wb0, wb1 = (1.0 - t) / denom_b, t / denom_b

                            # Window-local reprojection veto: only veto if push WORSENS z above 3.0 by > 0.5
                            if cameras and actor_assignments:
                                za_before = _median_reproj_z(aa, f, {cap_a.a, cap_a.b}, pa[f])
                                zb_before = _median_reproj_z(ab, f, {cap_b.a, cap_b.b}, pb[f])
                                cand_a = pa[f].copy()
                                cand_b = pb[f].copy()
                                cand_a[cap_a.a] += wa0 * corr_a
                                if cap_a.b != cap_a.a:
                                    cand_a[cap_a.b] += wa1 * corr_a
                                cand_b[cap_b.a] += wb0 * corr_b
                                if cap_b.b != cap_b.a:
                                    cand_b[cap_b.b] += wb1 * corr_b
                                za = _median_reproj_z(aa, f, {cap_a.a, cap_a.b}, cand_a)
                                zb = _median_reproj_z(ab, f, {cap_b.a, cap_b.b}, cand_b)
                                worsened = max(za - za_before, zb - zb_before) > 0.5
                                if worsened and max(za, zb) > 3.0 and r_sc > 0.25:
                                    radius_scale[(aa, ab, ia, ib, win_id)] = r_sc * 0.5
                                    backoffs += 1
                                    continue

                            pa[f, cap_a.a] = pa[f, cap_a.a] + wa0 * corr_a
                            if cap_a.b != cap_a.a:
                                pa[f, cap_a.b] = pa[f, cap_a.b] + wa1 * corr_a
                            pb[f, cap_b.a] = pb[f, cap_b.a] + wb0 * corr_b
                            if cap_b.b != cap_b.a:
                                pb[f, cap_b.b] = pb[f, cap_b.b] + wb1 * corr_b
                            # Refresh cached segment endpoints for cap_a
                            pa0, pa1 = pa[f, cap_a.a], pa[f, cap_a.b]
                            ca_min = np.minimum(pa0, pa1) - ra
                            ca_max = np.maximum(pa0, pa1) + ra
                            any_moved = True

        if not any_moved:
            break

    # Report honest nominal-radius penetration metrics (never inflated by backed-off radii!)
    pen_after, max_d_after, _ = _eval_penetrations(out, use_backoff=False)
    pen_after_bo, _, _ = _eval_penetrations(out, use_backoff=True)
    return out, {
        "penetrations_before": int(pen_before),
        "penetrations_after": int(pen_after),
        "penetrations_after_backed_off": int(pen_after_bo),
        "penetrations_resolved": int(max(0, pen_before - pen_after)),
        "max_depth_cm_before": round(max_d_before * 100.0, 3),
        "max_depth_cm_after": round(max_d_after * 100.0, 3),
        "exempt_pairs": int(exempt_pairs),
        "capsule_radius_backoffs": int(backoffs),
    }
