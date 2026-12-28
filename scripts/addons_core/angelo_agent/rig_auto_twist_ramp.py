# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Post-skinning limb twist-chain smoothing hook for Rig from Markers (``rig_auto_weights.clean_weights``).

Smooths jagged heat/proxy weight seams along multi-segment Rigify limb twist chains
(``DEF-forearm.*``, ``DEF-upper_arm.*``, ``DEF-thigh.*``, ``DEF-shin.*``) using the anisotropic
positive-weight harmonic Laplace solver while preserving total chain share ``S_F(v)`` and never
touching non-deform user vertex groups.

Uses ``SEAM`` mode automatically when Rigify B-bones are active (``bbone_segments > 1``) so jagged
heat-map boundaries become clean circumferential rings without double-smoothing B-bone interpolation,
and ``FULL`` coil-spring ramp mode when ``bbone_segments == 1``.
"""

from __future__ import annotations

import numpy as np

from .studios.twist_corrective.ramp_math import (
    MIN_PRUNE_WEIGHT,
    chain_aware_cap_weights,
    eval_partition_basis,
    solve_anisotropic_harmonic_u,
)


def _point(into, co):
    return tuple((into[:3, :3] @ np.asarray(co, dtype=np.float64) + into[:3, 3]).tolist())


def _limb_chains(bones, groups, into):
    """Discover multi-segment Rigify deform twist chains ordered proximal -> distal."""
    chains = []
    for side in ("L", "R"):
        for stem in ("forearm", "upper_arm", "thigh", "shin"):
            base = f"DEF-{stem}.{side}"
            if base not in groups or base not in bones:
                continue
            members = [g for g in groups if (g == base or g.startswith(base + ".")) and g in bones]
            if len(members) < 2:
                continue
            head0 = np.asarray(_point(into, bones[base].head_local), dtype=np.float64)
            tail0 = np.asarray(_point(into, bones[base].tail_local), dtype=np.float64)
            # Order along segment direction from proximal head to distal tail
            d = tail0 - head0
            dn = float(np.linalg.norm(d))
            if dn < 1e-9:
                continue
            d /= dn
            members.sort(key=lambda g: float(np.dot(np.asarray(_point(into, bones[g].head_local)) - head0, d)))
            start_pt = _point(into, bones[members[0]].head_local)
            end_pt = _point(into, bones[members[-1]].tail_local)
            has_bbones = any(int(getattr(bones[g], "bbone_segments", 1)) > 1 for g in members)
            chains.append((members, start_pt, end_pt, has_bbones))
    return chains


def apply(pts, edges, into, bones, groups, vw, dirty, *, mode="AUTO", report=None):
    """Smooth multi-segment limb twist chains in place on ``vw`` and return discovered chains for chain-aware capping.

    If ``report`` (a list) is provided, appends per-chain status dicts ``{chain, mode, converged, iterations,
    vertices_updated, skipped_reason}``.
    """
    chains = _limb_chains(bones, groups, into)
    if not chains:
        return []
    edge_pairs = edges.reshape(-1, 2).tolist() if len(edges) else []
    if not edge_pairs:
        return [c[0] for c in chains]
    pts_list = pts.tolist()

    for members, head_pt, tail_pt, has_bbones in chains:
        chain_set = set(members)
        region_ids = []
        shares = {}
        for vi, row in enumerate(vw):
            sf = sum(row.get(bn, 0.0) for bn in members)
            if sf > 0.02:
                region_ids.append(vi)
                shares[vi] = sf
        if len(region_ids) < 6:
            if report is not None:
                report.append({"chain": list(members), "skipped_reason": "too_few_vertices", "vertices_updated": 0})
            continue

        sol = solve_anisotropic_harmonic_u(
            pts_list, edge_pairs, head_pt, tail_pt, region_ids,
            anisotropy=6.0, solver="AUTO", max_iterations=600, tolerance=1e-5,
        )
        if not sol["converged"] and sol["harmonic_components"] > 0:
            if report is not None:
                report.append({
                    "chain": list(members), "converged": False, "iterations": sol["iterations"],
                    "residual": sol["residual"], "skipped_reason": "non_converged", "vertices_updated": 0,
                })
            continue
        u_map = sol["u_by_vertex"]
        m = len(members)
        # Actual segment midpoints along [head_pt, tail_pt] for SEAM mode; normalized bone-head projections for FULL mode
        eff_mode = ("SEAM" if has_bbones else "FULL") if mode == "AUTO" else str(mode).upper()
        h_arr = np.asarray(head_pt, dtype=np.float64)
        t_arr = np.asarray(tail_pt, dtype=np.float64)
        seg_v = t_arr - h_arr
        seg_l2 = float(np.dot(seg_v, seg_v))
        if eff_mode == "SEAM":
            if seg_l2 > 1e-12:
                node_ts = []
                for bn in members:
                    bh = np.asarray(_point(into, bones[bn].head_local), dtype=np.float64)
                    bt = np.asarray(_point(into, bones[bn].tail_local), dtype=np.float64)
                    mid = 0.5 * (bh + bt)
                    node_ts.append(max(0.0, min(1.0, float(np.dot(mid - h_arr, seg_v) / seg_l2))))
            else:
                node_ts = [(i + 0.5) / float(m) for i in range(m)]
            seam_hw = min(0.08, 0.25 / float(m))
        else:
            if seg_l2 > 1e-12 and m >= 3:
                raw_ts = [
                    float(np.dot(np.asarray(_point(into, bones[bn].head_local), dtype=np.float64) - h_arr, seg_v) / seg_l2)
                    for bn in members
                ]
                span = raw_ts[-1] - raw_ts[0]
                if span > 0.05 and all(raw_ts[i] <= raw_ts[i + 1] + 1e-6 for i in range(m - 1)):
                    node_ts = [max(0.0, min(1.0, (x - raw_ts[0]) / span)) for x in raw_ts]
                    node_ts[0], node_ts[-1] = 0.0, 1.0
                else:
                    node_ts = [i / float(m - 1) for i in range(m)]
            else:
                node_ts = [i / float(m - 1) for i in range(m)]
            seam_hw = None

        updated_cnt = 0
        for vi in region_ids:
            uv = u_map.get(vi)
            if uv is None:
                continue
            sf = shares[vi]
            row = vw[vi]
            basis_pairs = eval_partition_basis(uv, node_ts, basis="LINEAR", seam_half_width=seam_hw)
            new_sub = {members[idx]: sf * bw for idx, bw in basis_pairs if sf * bw > 1e-6}
            changed = False
            for bn in chain_set:
                if abs(row.get(bn, 0.0) - new_sub.get(bn, 0.0)) > 1e-5:
                    changed = True
                    break
            if not changed:
                continue
            for bn in chain_set:
                row.pop(bn, None)
            row.update(new_sub)
            dirty.add(vi)
            updated_cnt += 1
        if report is not None:
            report.append({
                "chain": list(members), "mode": eff_mode, "converged": bool(sol["converged"]),
                "iterations": int(sol["iterations"]), "vertices_updated": updated_cnt, "skipped_reason": None,
            })

    return [c[0] for c in chains]


def cap_vertex_weights(row, chains, max_influences=4):
    """Chain-aware top-K cap preserving twist chain totals before trimming to ``max_influences``."""
    protected = tuple(bn for ch in chains for bn in (ch[0], ch[-1]))
    return chain_aware_cap_weights(
        row, chains=chains, max_influences=max_influences, protected=protected, min_weight=MIN_PRUNE_WEIGHT,
    )


__all__ = ("apply", "cap_vertex_weights")
