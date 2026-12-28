# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Optical marker gap-filler (cubic Hermite + rigid-body Kabsch SVD) & marker-to-skeleton solver."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .quat import ensure_continuity, q_from_matrix


@dataclass
class MarkerGapReport:
    """Summary of C3D optical marker gap filling."""

    rigid_gaps_filled: int = 0
    cubic_gaps_filled: int = 0
    flagged_long_gaps: list[dict] = field(default_factory=list)


def kabsch_rigid_transform(src: np.ndarray, dst: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Solve optimal proper rigid transform ``(R, t)`` minimizing ``||R @ src[i] + t - dst[i]||^2``."""
    p = np.asarray(src, dtype=np.float64)
    q = np.asarray(dst, dtype=np.float64)
    c_p = np.mean(p, axis=0)
    c_q = np.mean(q, axis=0)
    p0 = p - c_p
    q0 = q - c_q
    h = p0.T @ q0
    u, _s, vt = np.linalg.svd(h)
    r = vt.T @ u.T
    if np.linalg.det(r) < 0.0:
        vt[-1, :] *= -1.0
        r = vt.T @ u.T
    t = c_q - r @ c_p
    return r, t


def _cubic_fill_1d_3d(pts: np.ndarray, left: int, right: int) -> None:
    """In-place cubic Hermite interpolation of a 3D trajectory between ``left`` and ``right``."""
    span = right - left
    if span <= 1:
        return
    p0 = pts[left]
    p1 = pts[right]
    m0 = (pts[left] - pts[left - 1]) if left > 0 and np.all(np.isfinite(pts[left - 1])) else (p1 - p0) / span
    m1 = (pts[right + 1] - pts[right]) if (right + 1 < len(pts) and np.all(np.isfinite(pts[right + 1]))) else (p1 - p0) / span
    t0 = m0 * span
    t1 = m1 * span
    for k in range(1, span):
        u = float(k) / float(span)
        u2 = u * u
        u3 = u2 * u
        h00 = 2.0 * u3 - 3.0 * u2 + 1.0
        h10 = u3 - 2.0 * u2 + u
        h01 = -2.0 * u3 + 3.0 * u2
        h11 = u3 - u2
        pts[left + k] = h00 * p0 + h10 * t0 + h01 * p1 + h11 * t1


def fill_marker_gaps(
    points: np.ndarray,
    valid: np.ndarray,
    *,
    labels: list[str] | None = None,
    rigid_groups: list[list[int]] | None = None,
    fps: float = 120.0,
    max_gap_s: float = 0.5,
) -> tuple[np.ndarray, np.ndarray, MarkerGapReport]:
    """Fill occluded optical marker gaps using rigid-body Kabsch SVD first, then cubic Hermite.

    Gaps exceeding ``max_gap_s`` without a rigid donor cluster are flagged instead of hallucinated.
    """
    pts = np.asarray(points, dtype=np.float64).copy()
    val = np.asarray(valid, dtype=bool).copy()
    n_frames, n_markers, _ = pts.shape
    names = labels or [f"Marker_{i}" for i in range(n_markers)]
    max_gap_frames = max(1, int(round(float(max_gap_s) * max(1.0, float(fps)))))
    report = MarkerGapReport()

    # Map each marker to its candidate rigid-body cluster indices (or nearest 4 markers in first valid frame)
    donor_map: dict[int, list[int]] = {}
    if rigid_groups:
        for grp in rigid_groups:
            for mi in grp:
                donor_map[mi] = [j for j in grp if j != mi]

    for m in range(n_markers):
        f = 0
        while f < n_frames:
            if val[f, m]:
                f += 1
                continue
            s = f
            while f < n_frames and not val[f, m]:
                f += 1
            e = f - 1
            run_len = e - s + 1
            left = s - 1
            right = e + 1

            # 1. Try rigid-body Kabsch reconstruction when >= 3 donor markers are visible across [left, right]
            donors = donor_map.get(m, [])
            rigid_ok = False
            if len(donors) >= 3 and (left >= 0 or right < n_frames):
                ref_f = left if left >= 0 else right
                vis_ref = [d for d in donors if val[ref_f, d]]
                if len(vis_ref) >= 3:
                    all_ok = True
                    filled_seg = np.empty((run_len, 3), dtype=np.float64)
                    for idx, fi in enumerate(range(s, e + 1)):
                        common = [d for d in vis_ref if val[fi, d]]
                        if len(common) < 3:
                            all_ok = False
                            break
                        r, t = kabsch_rigid_transform(pts[ref_f, common], pts[fi, common])
                        filled_seg[idx] = r @ pts[ref_f, m] + t
                    if all_ok:
                        # Blend linearly toward right boundary when both sides exist for exact C0 continuity
                        if left >= 0 and right < n_frames:
                            common_r = [d for d in vis_ref if val[right, d]]
                            if len(common_r) >= 3:
                                r_end, t_end = kabsch_rigid_transform(pts[ref_f, common_r], pts[right, common_r])
                                pred_r = r_end @ pts[ref_f, m] + t_end
                                err_r = pts[right, m] - pred_r
                                for idx in range(run_len):
                                    w = float(idx + 1) / float(run_len + 1)
                                    filled_seg[idx] += w * err_r
                        pts[s:e + 1, m] = filled_seg
                        val[s:e + 1, m] = True
                        report.rigid_gaps_filled += 1
                        rigid_ok = True

            if rigid_ok:
                continue

            # 2. Short gap cubic Hermite fallback
            if run_len > max_gap_frames:
                report.flagged_long_gaps.append({
                    "marker": names[m],
                    "start_frame": int(s),
                    "end_frame": int(e),
                    "duration_s": round(run_len / max(1.0, float(fps)), 3),
                })
                continue

            if left >= 0 and right < n_frames:
                _cubic_fill_1d_3d(pts[:, m, :], left, right)
                val[s:e + 1, m] = True
                report.cubic_gaps_filled += 1
            elif left >= 0:
                pts[s:e + 1, m] = pts[left, m]
                val[s:e + 1, m] = True
                report.cubic_gaps_filled += 1
            elif right < n_frames:
                pts[s:e + 1, m] = pts[right, m]
                val[s:e + 1, m] = True
                report.cubic_gaps_filled += 1

    return pts, val, report


# Standard Plug-in-Gait / OptiTrack / Vicon marker cluster prefixes -> canonical skeleton role.
MARKER_CLUSTER_ROLES = {
    "hips": ("LASI", "RASI", "LPSI", "RPSI", "PELV", "HIP", "SACR"),
    "chest": ("CLAV", "STRN", "C7", "T10", "CHEST", "TORSO"),
    "head": ("LFHD", "RFHD", "LBHD", "RBHD", "HEAD"),
    "leftUpperArm": ("LSHO", "LUPA", "LELB"),
    "leftLowerArm": ("LELB", "LFRM", "LWRA", "LWRB"),
    "rightUpperArm": ("RSHO", "RUPA", "RELB"),
    "rightLowerArm": ("RELB", "RFRM", "RWRA", "RWRB"),
    "leftUpperLeg": ("LTHI", "LKNE", "LASI"),
    "leftLowerLeg": ("LKNE", "LTIB", "LANK"),
    "leftFoot": ("LANK", "LHEE", "LTOE"),
    "rightUpperLeg": ("RTHI", "RKNE", "RASI"),
    "rightLowerLeg": ("RKNE", "RTIB", "RANK"),
    "rightFoot": ("RANK", "RHEE", "RTOE"),
}


def solve_markers_to_skeleton(
    points: np.ndarray,
    valid: np.ndarray,
    labels: list[str],
    *,
    role_clusters: dict[str, list[int]] | None = None,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Solve per-frame ``{role: (pos_F3, quat_wxyz_F4)}`` via Kabsch SVD on optical marker clusters."""
    pts = np.asarray(points, dtype=np.float64)
    val = np.asarray(valid, dtype=bool)
    n_frames = pts.shape[0]
    upper_labels = [str(lb).upper().split(":")[-1] for lb in labels]

    clusters = dict(role_clusters) if role_clusters else {}
    if not clusters:
        for role, keys in MARKER_CLUSTER_ROLES.items():
            matched = []
            for idx, ul in enumerate(upper_labels):
                if any(ul == k or ul.startswith(k) for k in keys):
                    matched.append(idx)
            if matched:
                clusters[role] = matched

    solved: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for role, idxs in clusters.items():
        if not idxs:
            continue
        # Pick first frame where maximum cluster markers are visible as rigid reference
        vis_counts = np.sum(val[:, idxs], axis=1)
        ref_f = int(np.argmax(vis_counts))
        if vis_counts[ref_f] == 0:
            continue
        pos_out = np.zeros((n_frames, 3), dtype=np.float64)
        quat_out = np.tile(np.array((1.0, 0.0, 0.0, 0.0), dtype=np.float64), (n_frames, 1))
        ref_vis = [i for i in idxs if val[ref_f, i]]
        ref_pts = pts[ref_f, ref_vis]
        ref_centroid = np.mean(ref_pts, axis=0)

        for f in range(n_frames):
            common = [i for i in ref_vis if val[f, i]]
            if len(common) >= 3:
                r, t = kabsch_rigid_transform(pts[ref_f, common], pts[f, common])
                pos_out[f] = r @ ref_centroid + t
                quat_out[f] = q_from_matrix(r)
            elif len(common) >= 1:
                pos_out[f] = np.mean(pts[f, common], axis=0)
                if f > 0:
                    quat_out[f] = quat_out[f - 1]
            elif f > 0:
                pos_out[f] = pos_out[f - 1]
                quat_out[f] = quat_out[f - 1]
        solved[role] = (pos_out, ensure_continuity(quat_out))
    return solved


def split_multi_actor_markers(labels: list[str], *, min_markers_per_actor: int = 3) -> dict[str, list[int]]:
    """Group C3D optical marker indices by actor namespace prefix (e.g. ``ActorA:LASI``, ``ActorB:LASI``).

    When fewer than 2 prefixes meet ``min_markers_per_actor``, returns a single ``{"actor_0": [...]}`` group.
    """
    by_prefix: dict[str, list[int]] = {}
    for idx, raw in enumerate(labels):
        s = str(raw or "").strip()
        if ":" in s:
            prefix = s.split(":", 1)[0].strip()
            if prefix:
                by_prefix.setdefault(prefix, []).append(idx)
    valid_groups = {p: idxs for p, idxs in by_prefix.items() if len(idxs) >= int(min_markers_per_actor)}
    if len(valid_groups) >= 2:
        return valid_groups
    return {"actor_0": list(range(len(labels)))}


def solve_multi_actor_markers_to_skeletons(
    points: np.ndarray,
    valid: np.ndarray,
    labels: list[str],
    *,
    min_markers_per_actor: int = 3,
) -> dict[str, dict[str, tuple[np.ndarray, np.ndarray]]]:
    """Solve one or more performers from a multi-actor C3D optical marker file -> ``{actor_id: solved_roles}``."""
    pts = np.asarray(points, dtype=np.float64)
    val = np.asarray(valid, dtype=bool)
    groups = split_multi_actor_markers(labels, min_markers_per_actor=min_markers_per_actor)
    out: dict[str, dict[str, tuple[np.ndarray, np.ndarray]]] = {}
    for actor_id, idxs in groups.items():
        if not idxs:
            continue
        sub_labels = [labels[i] for i in idxs]
        solved = solve_markers_to_skeleton(pts[:, idxs, :], val[:, idxs], sub_labels)
        if solved:
            out[actor_id] = solved
    return out
