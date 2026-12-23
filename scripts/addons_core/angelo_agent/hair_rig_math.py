# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Hair Physics Auto-Rig, Parallel-Transport Bone Roll, Smooth Weights & Colliders (NO_NUMPY_OK).

* Budget-aware strand clustering strictly inside ``(region, side)`` buckets (never merges L/R).
* Flip-free right-handed orthonormal bone frames via parallel transport anchored to outward scalp normal.
* Root-pinned (``Head=1.0``), strand-isolated Laplacian-smoothed, max-4-influence normalized weights.
* Auto-fitted Head/Neck/Chest/Arm sphere & capsule colliders shared with ``vrm_spring_solver`` and VRChat export.
"""

from collections import defaultdict
import math

from .hair_rig_math_helpers import (  # noqa: F401
    _project_point_to_chain_t,
    compute_smooth_hair_weights,
    fit_avatar_body_colliders,
)
from .hair_strand_math import (
    parallel_transport_frames,
    v_add,
    v_cross,
    v_dist,
    v_dot,
    v_len,
    v_mean,
    v_norm,
    v_scale,
    v_sub,
)

HAIR_RIG_META_PROP = "angelo_hair_rig_v1"

# Region-tuned VRChat PhysBone v1.1 + VRM SpringBone physics defaults (inspired by Ameli3's soft hair values).
REGION_PHYSICS_PRESETS = {
    "bangs": {
        "pull": 0.24, "momentum": 0.18, "stiffness": 0.30, "gravity": 0.35, "gravity_falloff": 0.90,
        "immobile": 0.45, "radius": 0.012, "max_angle": 28.0, "default_joints": 2,
    },
    "side_l": {
        "pull": 0.18, "momentum": 0.22, "stiffness": 0.22, "gravity": 0.72, "gravity_falloff": 0.90,
        "immobile": 0.35, "radius": 0.015, "max_angle": 40.0, "default_joints": 3,
    },
    "side_r": {
        "pull": 0.18, "momentum": 0.22, "stiffness": 0.22, "gravity": 0.72, "gravity_falloff": 0.90,
        "immobile": 0.35, "radius": 0.015, "max_angle": 40.0, "default_joints": 3,
    },
    "back": {
        "pull": 0.16, "momentum": 0.25, "stiffness": 0.18, "gravity": 0.85, "gravity_falloff": 0.92,
        "immobile": 0.32, "radius": 0.018, "max_angle": 45.0, "default_joints": 4,
    },
    "twintail_l": {
        "pull": 0.15, "momentum": 0.26, "stiffness": 0.16, "gravity": 0.95, "gravity_falloff": 0.92,
        "immobile": 0.28, "radius": 0.020, "max_angle": 55.0, "default_joints": 5,
    },
    "twintail_r": {
        "pull": 0.15, "momentum": 0.26, "stiffness": 0.16, "gravity": 0.95, "gravity_falloff": 0.92,
        "immobile": 0.28, "radius": 0.020, "max_angle": 55.0, "default_joints": 5,
    },
    "crown": {
        "pull": 0.28, "momentum": 0.16, "stiffness": 0.36, "gravity": 0.25, "gravity_falloff": 0.85,
        "immobile": 0.50, "radius": 0.010, "max_angle": 25.0, "default_joints": 2,
    },
    "unknown": {
        "pull": 0.18, "momentum": 0.24, "stiffness": 0.20, "gravity": 0.80, "gravity_falloff": 0.90,
        "immobile": 0.34, "radius": 0.015, "max_angle": 42.0, "default_joints": 3,
    },
}


def _resample_polyline(pts, arc_lengths, n_points):
    """Uniformly resample ``pts`` by arc length to exactly ``n_points`` (>= 2)."""
    n_points = max(2, int(n_points))
    if len(pts) < 2:
        p0 = pts[0] if pts else (0.0, 0.0, 0.0)
        return [p0] * n_points
    total = arc_lengths[-1] if arc_lengths and arc_lengths[-1] > 1e-9 else 0.0
    if total <= 1e-9:
        return [pts[0]] * n_points
    out = []
    for k in range(n_points):
        target = total * (k / float(n_points - 1))
        # Locate segment
        idx = 0
        while idx < len(arc_lengths) - 2 and arc_lengths[idx + 1] < target:
            idx += 1
        a0, a1 = arc_lengths[idx], arc_lengths[idx + 1]
        t = (target - a0) / max(1e-9, a1 - a0)
        t = max(0.0, min(1.0, t))
        p0, p1 = pts[idx], pts[idx + 1]
        out.append((
            p0[0] + (p1[0] - p0[0]) * t,
            p0[1] + (p1[1] - p0[1]) * t,
            p0[2] + (p1[2] - p0[2]) * t,
        ))
    return out


def _side_tag(strand, head_center):
    x = (strand.centerline[0][0] - head_center[0]) if strand.centerline else 0.0
    if x > 0.015:
        return "L"
    if x < -0.015:
        return "R"
    return "C"


def _strand_similarity_dist(a, b, head_radii):
    """Combined root-proximity + tangent-similarity + length-difference metric."""
    r_ref = max(1e-3, (head_radii[0] + head_radii[1] + head_radii[2]) / 3.0)
    d_root = v_dist(a.centerline[0], b.centerline[0]) / r_ref
    d_mid = v_dist(a.centerline[len(a.centerline) // 2], b.centerline[len(b.centerline) // 2]) / r_ref
    ta = v_norm(v_sub(a.centerline[-1], a.centerline[0]), (0.0, 0.0, -1.0))
    tb = v_norm(v_sub(b.centerline[-1], b.centerline[0]), (0.0, 0.0, -1.0))
    d_ang = 1.0 - max(-1.0, min(1.0, v_dot(ta, tb)))
    d_len = abs(a.length - b.length) / max(1e-3, max(a.length, b.length))
    return d_root * 1.4 + d_mid * 0.9 + d_ang * 1.6 + d_len * 0.6


def verify_bone_frames(frames):
    """Verify exact orthogonality, right-handedness (+1 det), and zero adjacent roll flips."""
    max_ortho_err = 0.0
    neg_handed = 0
    roll_flips = 0
    for idx, (t_v, n_v, b_v) in enumerate(frames):
        # Note: frame basis is (X=B, Y=T, Z=N) -> right-handed when det([B, T, N]) == +1
        # Wait: B = T x N => (T x N) . B = +1 => det([T, N, B]) = +1 and det([B, T, N]) = +1!
        det = v_dot(v_cross(b_v, t_v), n_v)
        if det < 0.0:
            neg_handed += 1
        err = max(
            abs(v_len(t_v) - 1.0),
            abs(v_len(n_v) - 1.0),
            abs(v_len(b_v) - 1.0),
            abs(v_dot(t_v, n_v)),
            abs(v_dot(t_v, b_v)),
            abs(v_dot(n_v, b_v)),
            abs(abs(det) - 1.0),
        )
        if err > max_ortho_err:
            max_ortho_err = err
        if idx > 0:
            prev_n = frames[idx - 1][1]
            prev_t = frames[idx - 1][0]
            # Check continuity of transported normal after factoring out tangent turn
            if v_dot(prev_t, t_v) > 0.0 and v_dot(prev_n, n_v) < 0.0:
                roll_flips += 1
    return {
        "max_ortho_err": round(max_ortho_err, 8),
        "negative_handed_frames": neg_handed,
        "roll_flips": roll_flips,
    }


def cluster_strands_for_bones(
    analysis,
    *,
    bone_budget=24,
    max_bones_per_chain=5,
    min_bones_per_chain=2,
    head_bone="Head",
    name_prefix="",
):
    """Cluster analyzed hair strands into budget-aware bone chains with parallel-transport roll frames.

    * Never clusters across L/R symmetry sides or dissimilar semantic regions.
    * Allocates denser joint counts to long/collision-prone zones (twintails, long back).
    * Computes orthonormal right-handed parallel-transport frames ``(T, N_outward, B)`` per bone.
    """
    budget = max(2, int(bone_budget))
    min_j = max(1, int(min_bones_per_chain))
    max_j = max(min_j, int(max_bones_per_chain))
    hc, hr = analysis.head_center, analysis.head_radii

    # Filter dynamic hair strands (skip tiny accessories and degenerate zero-length fragments)
    eligible = [
        (si, s) for si, s in enumerate(analysis.strands)
        if s.region != "accessory" and s.topology != "UNRESOLVED" and len(s.centerline) >= 2 and s.length >= 0.015
    ]
    if not eligible:
        return {"chains": [], "total_bones": 0, "strand_to_chain": {}, "frame_checks": {"max_ortho_err": 0.0, "negative_handed_frames": 0, "roll_flips": 0}}

    # Partition into (region, side) buckets so opposite sides or different regions NEVER merge
    buckets = defaultdict(list)
    for si, s in eligible:
        side = _side_tag(s, hc)
        buckets[(s.region, side)].append((si, s))

    # Start with one cluster per strand inside each bucket, then greedily merge closest pairs
    # within the largest-overshoot bucket until chain count fits cleanly inside bone_budget.
    clusters = []  # list of dict(region, side, members=[(si, s), ...])
    for (region, side), items in sorted(buckets.items()):
        for item in items:
            clusters.append({"region": region, "side": side, "members": [item]})

    def _desired_joints(cl):
        preset = REGION_PHYSICS_PRESETS.get(cl["region"], REGION_PHYSICS_PRESETS["unknown"])
        max_len = max(s.length for _, s in cl["members"])
        rz = max(0.05, hr[2])
        len_joints = int(round(max_len / max(0.05, 0.55 * rz)))
        base = max(preset["default_joints"], len_joints)
        return max(min_j, min(max_j, base))

    def _total_planned_bones():
        return sum(_desired_joints(c) for c in clusters)

    # Greedily merge closest same-(region, side) clusters until total bones <= budget
    while _total_planned_bones() > budget:
        best_pair = None
        best_dist = 1e30
        for i in range(len(clusters)):
            ci = clusters[i]
            for j in range(i + 1, len(clusters)):
                cj = clusters[j]
                if ci["region"] != cj["region"] or ci["side"] != cj["side"]:
                    continue
                # Representative distance between primary strands of each cluster
                rep_a = max(ci["members"], key=lambda x: x[1].length)[1]
                rep_b = max(cj["members"], key=lambda x: x[1].length)[1]
                d = _strand_similarity_dist(rep_a, rep_b, hr)
                if d < best_dist:
                    best_dist = d
                    best_pair = (i, j)
        if best_pair is None:
            break
        i, j = best_pair
        clusters[i]["members"].extend(clusters[j]["members"])
        clusters.pop(j)

    # If still over budget (many distinct buckets), scale down joint counts uniformly above min_j
    joint_counts = [_desired_joints(c) for c in clusters]
    while sum(joint_counts) > budget and any(j > min_j for j in joint_counts):
        idx_max = max(range(len(joint_counts)), key=lambda k: joint_counts[k])
        joint_counts[idx_max] -= 1

    # Build final chains with resampled centerlines & parallel-transport bone frames
    chains = []
    strand_to_chain = {}
    max_ortho_err = 0.0
    neg_handed = 0
    roll_flips = 0
    region_seq = defaultdict(int)

    for ci, (cl, n_joints) in enumerate(zip(clusters, joint_counts)):
        region, side = cl["region"], cl["side"]
        region_seq[(region, side)] += 1
        seq = region_seq[(region, side)]
        tag = region.title().replace("_", "")
        pfx = f"Hair_{name_prefix}_" if name_prefix else "Hair_"
        chain_name = f"{pfx}{tag}_{side}_{seq:02d}"

        # Average resampled centerlines weighted by strand length so dominant locks guide the chain
        resampled_members = []
        weights_m = []
        for si, s in cl["members"]:
            resampled_members.append(_resample_polyline(s.centerline, s.arc_lengths, n_joints + 1))
            weights_m.append(max(1e-3, s.length))
            strand_to_chain[si] = ci

        w_sum = sum(weights_m)
        chain_pts = []
        for k in range(n_joints + 1):
            px = sum(rm[k][0] * wm for rm, wm in zip(resampled_members, weights_m)) / w_sum
            py = sum(rm[k][1] * wm for rm, wm in zip(resampled_members, weights_m)) / w_sum
            pz = sum(rm[k][2] * wm for rm, wm in zip(resampled_members, weights_m)) / w_sum
            chain_pts.append((px, py, pz))

        # Guarantee minimum segment length so zero-length bones never occur in Blender EditBone
        for k in range(1, len(chain_pts)):
            if v_dist(chain_pts[k - 1], chain_pts[k]) < 0.008:
                prev_dir = v_norm(v_sub(chain_pts[k - 1], chain_pts[k - 2]), (0.0, 0.0, -1.0)) if k >= 2 else (0.0, 0.0, -1.0)
                chain_pts[k] = v_add(chain_pts[k - 1], v_scale(prev_dir, 0.015))

        # Outward normal at root anchored cleanly away from head center (projected orthogonal to tangent)
        outward_hint = v_norm(v_sub(chain_pts[0], hc), (0.0, -1.0, 0.0))
        frames = parallel_transport_frames(chain_pts, outward_hint)
        # Per-bone segment frames (one per bone k = 0..n_joints-1)
        bone_frames = []
        bones = []
        for k in range(n_joints):
            head_p = chain_pts[k]
            tail_p = chain_pts[k + 1]
            seg_t = v_norm(v_sub(tail_p, head_p), frames[k][0])
            # Re-project transported outward normal N orthogonal to exact bone Y axis (seg_t)
            n_proj = v_sub(frames[k][1], v_scale(seg_t, v_dot(frames[k][1], seg_t)))
            n_u = v_norm(n_proj, frames[k][1])
            b_u = v_norm(v_cross(seg_t, n_u), frames[k][2])
            n_u = v_norm(v_cross(b_u, seg_t), n_u)
            bone_frames.append((seg_t, n_u, b_u))
            bones.append({
                "name": f"{chain_name}_{k:02d}",
                "parent": head_bone if k == 0 else f"{chain_name}_{k - 1:02d}",
                "head": [round(c, 6) for c in head_p],
                "tail": [round(c, 6) for c in tail_p],
                "tangent_y": [round(c, 6) for c in seg_t],
                "outward_z": [round(c, 6) for c in n_u],
                "binormal_x": [round(c, 6) for c in b_u],
                "length": round(v_dist(head_p, tail_p), 6),
            })
        chk = verify_bone_frames(bone_frames)
        if chk["max_ortho_err"] > max_ortho_err:
            max_ortho_err = chk["max_ortho_err"]
        neg_handed += chk["negative_handed_frames"]
        roll_flips += chk["roll_flips"]

        preset = REGION_PHYSICS_PRESETS.get(region, REGION_PHYSICS_PRESETS["unknown"])
        chains.append({
            "name": chain_name,
            "region": region,
            "side": side,
            "root_bone": bones[0]["name"],
            "parent_bone": head_bone,
            "strand_indices": [si for si, _ in cl["members"]],
            "strand_ids": [s.strand_id for _, s in cl["members"]],
            "bones": bones,
            "physics": dict(preset),
            "limit_axis": "+Z_OUTWARD",
        })

    frame_checks = {
        "max_ortho_err": round(max_ortho_err, 8),
        "negative_handed_frames": neg_handed,
        "roll_flips": roll_flips,
    }
    return {
        "chains": chains,
        "total_bones": sum(len(c["bones"]) for c in chains),
        "strand_to_chain": strand_to_chain,
        "frame_checks": frame_checks,
    }
