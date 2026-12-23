# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Strand-Aware Hair Topology Optimizer & 大・中・小 Rhythm Engine (NO_NUMPY_OK).

* Whole-ring curvature-adaptive reduction via priority queue (never destructive generic edge-collapse).
* Protects roots, tips, sharp curls, and UV continuity; reports shortfalls honestly if budget conflicts.
* Deterministic spatially-correlated Large/Medium/Small strand rhythm variation with strict root pinning.
* Neighbor-aware uniformity lint that allows intentional symmetric bangs while flagging stiff parallel runs.
"""

import heapq
import math
import random

from .hair_optimize_math_helpers import (
    _face_tri_count,
    _is_closed_ring,
    _rebuild_strand_faces,
    _ring_removal_cost,
    _ring_turn_deg,
)
from .hair_strand_math import (
    v_add,
    v_dist,
    v_dot,
    v_scale,
    v_sub,
)

# Preset VRChat / Game hair triangle budgets
HAIR_TRI_BUDGETS = {
    "MOBILE": 8000,
    "VRCHAT_GOOD": 16000,
    "VRCHAT_MEDIUM": 28000,
    "HERO": 40000,
}


def optimize_hair_strands(
    verts,
    faces,
    analysis,
    *,
    face_uvs=None,
    target_tris=None,
    reduction_ratio=0.45,
    max_centerline_err_frac=0.005,
    max_angle_deg=24.0,
):
    """Curvature-adaptive whole-ring optimization across all structured strands in ``analysis``.

    Preserves roots, tips, sharp curls, and non-structured strands untouched. Returns compacted
    ``(verts, faces, face_uvs, old_to_new_vert, metrics)`` with honest budget-shortfall reporting.
    """
    pre_tris = _face_tri_count(faces)
    if target_tris is None:
        ratio = max(0.05, min(0.95, float(reduction_ratio)))
        goal_tris = max(4, int(round(pre_tris * (1.0 - ratio))))
    else:
        goal_tris = max(4, int(target_tris))

    # Track alive ring lists per optimizable strand
    optimizable = {}
    alive_rings = {}
    closed_flags = {}
    strand_tri_gain = {}

    for si, strand in enumerate(analysis.strands):
        if strand.topology not in ("OPEN_STRIP", "CLOSED_TUBE", "THICK_STRIP", "TRI_TIP"):
            continue
        if len(strand.rings) < 3:
            continue
        lens = {len(r) for r in strand.rings}
        if len(lens) != 1 or next(iter(lens)) < 2:
            continue
        is_closed = _is_closed_ring(strand, faces)
        n_c = len(strand.rings[0])
        quads_per_row = n_c if is_closed else (n_c - 1)
        # Verify the strand actually matches standard quad strip connectivity before rebuilding
        expected_strip_faces = quads_per_row * (len(strand.rings) - 1)
        if len(strand.face_indices) < expected_strip_faces:
            continue
        optimizable[si] = strand
        alive_rings[si] = list(range(len(strand.rings)))
        closed_flags[si] = is_closed
        strand_tri_gain[si] = quads_per_row * 2

    # Populate global min-heap: (score, strand_idx, ring_idx, version_stamp)
    heap = []
    versions = {si: 0 for si in optimizable}
    for si, strand in optimizable.items():
        al = alive_rings[si]
        for pos in range(1, len(al) - 1):
            res = _ring_removal_cost(
                verts, strand, al, pos,
                max_centerline_err_frac=max_centerline_err_frac,
                max_angle_deg=max_angle_deg,
            )
            if res is not None:
                score, cl_err = res
                heapq.heappush(heap, (score, si, al[pos], 0, cl_err))

    cur_tris = pre_tris
    removed_rings = 0
    max_cl_err_seen = 0.0

    while heap and cur_tris > goal_tris:
        score, si, ri, ver, cl_err = heapq.heappop(heap)
        if ver != versions[si]:
            continue
        al = alive_rings[si]
        if len(al) <= 2 or ri not in al:
            continue
        pos = al.index(ri)
        if pos <= 0 or pos >= len(al) - 1:
            continue
        # Remove ring ri cleanly
        al.pop(pos)
        versions[si] += 1
        cur_tris -= strand_tri_gain[si]
        removed_rings += 1
        if cl_err > max_cl_err_seen:
            max_cl_err_seen = cl_err
        # Re-score all remaining interior rings of this strand (fast; strands have 4-64 rings)
        strand = optimizable[si]
        v_now = versions[si]
        for npos in range(1, len(al) - 1):
            res = _ring_removal_cost(
                verts, strand, al, npos,
                max_centerline_err_frac=max_centerline_err_frac,
                max_angle_deg=max_angle_deg,
            )
            if res is not None:
                nscore, ncl = res
                heapq.heappush(heap, (nscore, si, al[npos], v_now, ncl))

    # Assemble output faces & UVs (preserving untouched strands & unresolved faces verbatim!)
    out_faces_raw = []
    out_uvs_raw = [] if face_uvs is not None else None
    handled_faces = set()

    for si, strand in enumerate(analysis.strands):
        handled_faces.update(strand.face_indices)
        if si in optimizable and len(alive_rings[si]) < len(strand.rings):
            s_faces, s_uvs = _rebuild_strand_faces(
                verts, faces, face_uvs, strand, alive_rings[si], closed_flags[si],
            )
            out_faces_raw.extend(s_faces)
            if out_uvs_raw is not None and s_uvs is not None:
                out_uvs_raw.extend(s_uvs)
        else:
            for fi in strand.face_indices:
                out_faces_raw.append(tuple(faces[fi]))
                if out_uvs_raw is not None:
                    out_uvs_raw.append(list(face_uvs[fi]))

    for fi in range(len(faces)):
        if fi not in handled_faces:
            out_faces_raw.append(tuple(faces[fi]))
            if out_uvs_raw is not None:
                out_uvs_raw.append(list(face_uvs[fi]))

    # Compact vertex array so no orphaned vertices remain
    used_verts = sorted({v for f in out_faces_raw for v in f})
    old_to_new = {ov: nv for nv, ov in enumerate(used_verts)}
    new_verts = [verts[ov] for ov in used_verts]
    new_faces = [tuple(old_to_new[v] for v in f) for f in out_faces_raw]
    post_tris = _face_tri_count(new_faces)

    # Check non-manifold & degenerate faces on output
    edge_counts = {}
    degenerate = 0
    for f in new_faces:
        if len(set(f)) < 3:
            degenerate += 1
        k = len(f)
        for i in range(k):
            a, b = f[i], f[(i + 1) % k]
            ek = (a, b) if a < b else (b, a)
            edge_counts[ek] = edge_counts.get(ek, 0) + 1
    non_manifold = sum(1 for c in edge_counts.values() if c > 2)

    shortfall = max(0, post_tris - goal_tris)
    shortfall_reason = ""
    if shortfall > 0:
        shortfall_reason = (
            f"Stopped at {post_tris} tris ({shortfall} above target {goal_tris}) to protect "
            f"roots, tips, and bends > {max_angle_deg:.1f} deg within {max_centerline_err_frac * 100:.2f}% centerline error"
        )

    return {
        "verts": new_verts,
        "faces": new_faces,
        "face_uvs": out_uvs_raw,
        "old_to_new_vert": old_to_new,
        "metrics": {
            "pre_tris": pre_tris,
            "post_tris": post_tris,
            "target_tris": goal_tris,
            "removed_rings": removed_rings,
            "reduction_pct": round(100.0 * (pre_tris - post_tris) / max(1, pre_tris), 2),
            "max_centerline_err_frac": round(max_cl_err_seen, 6),
            "non_manifold_edges": non_manifold,
            "degenerate_faces": degenerate,
            "shortfall_tris": shortfall,
            "shortfall_reason": shortfall_reason,
        },
    }


# ---------------------------------------------------------------------------
# 大・中・小 Strand Rhythm Variation & Uniformity Lint
# ---------------------------------------------------------------------------

def apply_hair_rhythm(
    verts,
    analysis,
    *,
    width_var=0.22,
    bend_var=0.18,
    splay_var=0.14,
    seed=42,
    hierarchy_ratio=(0.35, 0.45, 0.20),
):
    """Apply deterministic Large/Medium/Small (大・中・小) rhythm variation with strict root pinning.

    * Assigns strands within each region to alternating Large / Medium / Small tiers so thin accent
      strands sit beside broad hero locks (Ameli3's width-contrast principle).
    * Modulates cross-section width around each ring's centerline, shifts bend peak along V, and
      adds gentle tip splay—while keeping root ring displacement strictly ``0.0``.
    """
    out = [tuple(p) for p in verts]
    rng = random.Random(int(seed))
    w_amp = max(0.0, min(0.65, float(width_var)))
    b_amp = max(0.0, min(0.50, float(bend_var)))
    s_amp = max(0.0, min(0.50, float(splay_var)))

    tier_counts = {"large": 0, "medium": 0, "small": 0}
    max_root_disp = 0.0
    by_region = analysis.by_region()

    for region, strands in by_region.items():
        if region == "accessory":
            continue
        # Sort strands spatially by azimuth around head center so neighboring locks get contrasting tiers
        hc = analysis.head_center
        ordered = sorted(
            strands,
            key=lambda s: math.atan2(s.centerline[0][0] - hc[0], -(s.centerline[0][1] - hc[1])) if s.centerline else 0.0,
        )
        # Interleave Large, Medium, Small pattern deterministically (L, S, M, L, M, S...) for strong neighbor contrast
        pattern = ("large", "small", "medium", "large", "medium", "small")
        for idx, strand in enumerate(ordered):
            if strand.topology == "UNRESOLVED" or len(strand.rings) < 2:
                continue
            tier = pattern[(idx + rng.randint(0, 1)) % len(pattern)]
            tier_counts[tier] += 1
            if tier == "large":
                w_scale = 1.0 + w_amp * rng.uniform(0.45, 1.0)
            elif tier == "small":
                w_scale = max(0.35, 1.0 - w_amp * rng.uniform(0.55, 1.0))
            else:
                w_scale = 1.0 + w_amp * rng.uniform(-0.20, 0.20)

            bend_peak_v = rng.uniform(0.28, 0.78)
            bend_sign = rng.choice((-1.0, 1.0))
            bend_mag = strand.length * b_amp * 0.14 * bend_sign
            splay_mag = strand.length * s_amp * 0.12 * rng.uniform(-1.0, 1.0)

            tot_arc = max(1e-5, strand.length)
            for ri, ring in enumerate(strand.rings):
                # Strict root pinning: ring 0 NEVER moves!
                if ri == 0 or ri in strand.protected_rings and ri == 0:
                    continue
                v_frac = (strand.arc_lengths[ri] / tot_arc) if ri < len(strand.arc_lengths) else (ri / max(1, len(strand.rings) - 1))
                # Smooth fade-in from root (0 at root -> 1 by v=0.2)
                root_fade = min(1.0, v_frac / 0.20)
                root_fade = root_fade * root_fade * (3.0 - 2.0 * root_fade)
                eff_w_scale = 1.0 + (w_scale - 1.0) * root_fade

                c = strand.centerline[ri]
                _t_v, n_v, b_v = strand.frames[min(ri, len(strand.frames) - 1)]
                # Gaussian bell bend centered at randomized curve height (Ameli3's curve-height principle)
                bell = math.exp(-((v_frac - bend_peak_v) ** 2) / 0.08) * root_fade
                # Tip splay grows quadratically toward tip
                splay = (v_frac * v_frac) * root_fade
                center_shift = v_add(v_scale(n_v, bend_mag * bell), v_scale(b_v, splay_mag * splay))

                for vi in ring:
                    rel = v_sub(verts[vi], c)
                    b_comp = v_dot(rel, b_v)
                    n_comp = v_dot(rel, n_v)
                    t_comp = v_dot(rel, _t_v)
                    scaled_rel = v_add(
                        v_add(v_scale(b_v, b_comp * eff_w_scale), v_scale(n_v, n_comp)),
                        v_scale(_t_v, t_comp),
                    )
                    out[vi] = v_add(v_add(c, center_shift), scaled_rel)

            # Move tip apex consistently if APEX tip
            if strand.tip_kind == "APEX" and strand.tip_vertex >= 0:
                _t_v, n_v, b_v = strand.frames[-1]
                bell = math.exp(-((1.0 - bend_peak_v) ** 2) / 0.08)
                tip_shift = v_add(v_scale(n_v, bend_mag * bell), v_scale(b_v, splay_mag))
                out[strand.tip_vertex] = v_add(verts[strand.tip_vertex], tip_shift)

            # Verify root pin invariant
            for vi in strand.rings[0]:
                d = v_dist(verts[vi], out[vi])
                if d > max_root_disp:
                    max_root_disp = d

    return {
        "verts": out,
        "metrics": {
            "tiers": tier_counts,
            "max_root_displacement_m": round(max_root_disp, 8),
            "seed": int(seed),
        },
    }


def audit_hair_rhythm(analysis):
    """Uniformity lint comparing neighboring locks within each semantic region.

    Flags monotonous parallel same-width / same-length runs ("stiff 3D look") while allowing
    intentional left-right symmetric bangs.
    """
    issues = []
    region_scores = {}
    hc = analysis.head_center

    for region, strands in analysis.by_region().items():
        if region == "accessory":
            continue
        valid = [s for s in strands if s.topology != "UNRESOLVED" and len(s.rings) >= 2]
        if len(valid) < 3:
            region_scores[region] = 100.0
            continue
        # Sort neighbors by azimuth
        valid.sort(key=lambda s: math.atan2(s.centerline[0][0] - hc[0], -(s.centerline[0][1] - hc[1])))
        widths = [s.mean_width for s in valid]
        lengths = [s.length for s in valid]
        mean_w = sum(widths) / len(widths)
        mean_l = sum(lengths) / len(lengths)
        w_std = math.sqrt(sum((w - mean_w) ** 2 for w in widths) / len(widths))
        l_std = math.sqrt(sum((l - mean_l) ** 2 for l in lengths) / len(lengths))
        w_cv = w_std / max(1e-5, mean_w)
        l_cv = l_std / max(1e-5, mean_l)

        # Count consecutive nearly-identical neighbors (ignoring L/R mirror symmetry across X=hc[0])
        monotonous_pairs = 0
        for i in range(len(valid) - 1):
            a, b = valid[i], valid[i + 1]
            is_lr_mirror = (a.centerline[0][0] - hc[0]) * (b.centerline[0][0] - hc[0]) < 0.0
            if is_lr_mirror and region == "bangs":
                continue
            dw = abs(a.mean_width - b.mean_width) / max(1e-5, max(a.mean_width, b.mean_width))
            dl = abs(a.length - b.length) / max(1e-5, max(a.length, b.length))
            if dw < 0.08 and dl < 0.08:
                monotonous_pairs += 1

        score = 100.0
        if w_cv < 0.10:
            score -= 30.0
            issues.append({
                "region": region,
                "code": "UNIFORM_WIDTH",
                "message": f"Region '{region}' has uniform strand widths (CV={w_cv:.2f}); add 大・中・小 width contrast",
            })
        if l_cv < 0.07:
            score -= 20.0
            issues.append({
                "region": region,
                "code": "UNIFORM_LENGTH",
                "message": f"Region '{region}' has uniform strand lengths (CV={l_cv:.2f}); vary tip stagger",
            })
        if monotonous_pairs >= max(2, len(valid) // 2):
            score -= 25.0
            issues.append({
                "region": region,
                "code": "PARALLEL_MONOTONY",
                "message": f"Region '{region}' has {monotonous_pairs} nearly identical adjacent strand pairs",
            })
        region_scores[region] = max(0.0, score)

    overall = (sum(region_scores.values()) / len(region_scores)) if region_scores else 100.0
    return {
        "rhythm_score": round(overall, 1),
        "region_scores": {k: round(v, 1) for k, v in region_scores.items()},
        "issue_count": len(issues),
        "issues": issues,
    }
