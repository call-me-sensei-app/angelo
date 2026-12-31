# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-shell & lining bridge construction for ``POINT`` mode (C++ KDTree or bounded grid fallback).

Pure-NumPy / optional ``mathutils.kdtree`` (zero ``bpy``). Couples non-1-to-1 inner linings and
disconnected garment trims/collars across components with symmetric degree-budgeted positive
conductances while never bridging across incompatible anatomical domains or distant unrelated props.
"""

import numpy as np

from .weight_inpaint_shells import (
    _SpatialIndex,
    _parts_bridge_compatible,
    connected_components_from_edges,
)
from .weight_inpaint_spec import SHELL_INNER_FOLLOWER


def build_cross_shell_bridges(
    verts,
    edges,
    edge_weights,
    *,
    shell_roles,
    lining_bridges,
    confident_mask,
    hard_ties=(),
    part_tags=None,
    eta=0.55,
):
    """Build symmetric degree-budgeted positive cross-shell bridges for ``POINT`` mode.

    Returns ``(b_edges, b_weights, total_count, lining_count, detached_count)``.
    """
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n = len(v)
    if n == 0:
        return np.zeros((0, 2), dtype=np.int32), np.zeros(0, dtype=np.float64), 0, 0, 0

    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2) if len(edges) else np.zeros((0, 2), dtype=np.int32)
    ew = np.asarray(edge_weights, dtype=np.float64).reshape(-1) if len(edge_weights) else np.zeros(0, dtype=np.float64)
    surf_deg = np.zeros(n, dtype=np.float64)
    if len(e):
        np.add.at(surf_deg, e[:, 0], ew)
        np.add.at(surf_deg, e[:, 1], ew)
    pos_deg = surf_deg[surf_deg > 1e-12]
    med_deg = float(np.median(pos_deg)) if len(pos_deg) else 1.0

    proposed = {}
    lining_keys = set()

    def _add_prop(a, b, w, *, allow_lining=False):
        ia, ib = int(a), int(b)
        if ia == ib or w <= 0.0:
            return
        if not allow_lining and (shell_roles[ia] == SHELL_INNER_FOLLOWER or shell_roles[ib] == SHELL_INNER_FOLLOWER):
            return
        if part_tags is not None and not _parts_bridge_compatible(part_tags[ia], part_tags[ib]):
            return
        key = (ia, ib) if ia < ib else (ib, ia)
        proposed[key] = proposed.get(key, 0.0) + float(w)
        if allow_lining:
            lining_keys.add(key)

    # 1. Explicit non-1-to-1 (or inpaint-masked) lining bridges.
    coupled_verts = {int(inn) for inn, _out in (hard_ties or ())}
    for inn, out, frac in lining_bridges or ():
        coupled_verts.add(int(inn))
        base_d = max(surf_deg[inn], med_deg)
        _add_prop(inn, out, 2.5 * base_d * float(frac), allow_lining=True)

    # 2. Disconnected sub-shells -> couple nearby non-follower vertices across components within envelope.
    comp_id, comps = connected_components_from_edges(n, e)
    if len(comps) > 1:
        diag = max(float(np.linalg.norm(v.max(axis=0) - v.min(axis=0))), 1e-6)
        med_edge = float(np.median(np.linalg.norm(v[e[:, 1]] - v[e[:, 0]], axis=1))) if len(e) else 0.01 * diag
        bridge_rad = max(min(0.08 * diag, max(0.03 * diag, 3.5 * med_edge)), 1.35 * med_edge)
        max_fallback_d = max(0.25 * diag, 0.25)
        sidx = _SpatialIndex(v, bridge_rad)
        conf = np.asarray(confident_mask, dtype=bool)
        comp_has_anchor = [bool(np.any(conf[m])) for m in comps]
        comp_is_coupled_lining = [
            all(shell_roles[int(x)] == SHELL_INNER_FOLLOWER or int(x) in coupled_verts for x in m)
            for m in comps
        ]

        for cid, members in enumerate(comps):
            if comp_is_coupled_lining[cid]:
                continue
            is_unanchored = not comp_has_anchor[cid]
            found_any = False
            for i in members:
                if shell_roles[i] == SHELL_INNER_FOLLOWER:
                    continue
                pt_i = part_tags[i] if part_tags is not None else None
                best = []
                for j, d in sidx.range_query(i, bridge_rad):
                    if comp_id[j] == cid or shell_roles[j] == SHELL_INNER_FOLLOWER:
                        continue
                    if part_tags is not None and not _parts_bridge_compatible(pt_i, part_tags[j]):
                        continue
                    best.append((d, j))
                if best:
                    best.sort(key=lambda kv: (kv[0], kv[1]))
                    sig = max(0.35 * bridge_rad, 1e-4)
                    for d, j in best[:3]:
                        _add_prop(i, j, (1.5 if is_unanchored else 0.5) * med_deg * float(np.exp(-((d / sig) ** 2))))
                        found_any = True

            # Bounded per-vertex anatomy-compatible fallback for floating collars/trims (never distant props).
            if is_unanchored and not found_any:
                non_fol = members[shell_roles[members] != SHELL_INNER_FOLLOWER]
                other_pool = np.flatnonzero((comp_id != cid) & conf & (shell_roles != SHELL_INNER_FOLLOWER))
                if len(other_pool) == 0:
                    other_pool = np.flatnonzero((comp_id != cid) & (shell_roles != SHELL_INNER_FOLLOWER))
                if len(non_fol) and len(other_pool):
                    max_fb_d2 = max_fallback_d * max_fallback_d
                    step = max(1, len(non_fol) // 64)
                    for mv in non_fol[::step]:
                        if part_tags is not None:
                            compat_mask = np.array([_parts_bridge_compatible(part_tags[mv], part_tags[o]) for o in other_pool], dtype=bool)
                            cand_pool = other_pool[compat_mask]
                        else:
                            cand_pool = other_pool
                        if len(cand_pool) == 0:
                            continue
                        dm = np.sum((v[cand_pool] - v[mv][None, :]) ** 2, axis=1)
                        in_env = np.flatnonzero(dm <= max_fb_d2)
                        if len(in_env) == 0:
                            continue
                        dm_e = dm[in_env]
                        k_nn = min(2, len(in_env))
                        nn_loc = np.argpartition(dm_e, k_nn - 1)[:k_nn] if k_nn < len(dm_e) else np.arange(len(dm_e))
                        dmin = max(float(np.sqrt(np.min(dm_e[nn_loc]))), 1e-5)
                        for loc in nn_loc:
                            d = float(np.sqrt(dm_e[loc]))
                            _add_prop(int(mv), int(cand_pool[int(in_env[int(loc)])]), med_deg * (dmin / max(d, dmin)))

    if not proposed:
        return np.zeros((0, 2), dtype=np.int32), np.zeros(0, dtype=np.float64), 0, 0, 0

    keys_sorted = sorted(proposed.keys())
    b_edges = np.array(keys_sorted, dtype=np.int32)
    b_raw = np.array([proposed[k] for k in keys_sorted], dtype=np.float64)

    prop_deg = np.zeros(n, dtype=np.float64)
    np.add.at(prop_deg, b_edges[:, 0], b_raw)
    np.add.at(prop_deg, b_edges[:, 1], b_raw)
    is_lining = (shell_roles == SHELL_INNER_FOLLOWER)
    budget = np.where(is_lining | (surf_deg <= 1e-9), 4.0 * np.maximum(surf_deg, med_deg), float(eta) * np.maximum(surf_deg, med_deg))
    scale_v = np.minimum(1.0, budget / np.maximum(prop_deg, 1e-12))
    b_final = b_raw * np.minimum(scale_v[b_edges[:, 0]], scale_v[b_edges[:, 1]])
    keep = b_final > 1e-12
    kept_keys = [keys_sorted[i] for i in np.flatnonzero(keep).tolist()]
    lin_cnt = sum(1 for k in kept_keys if k in lining_keys)
    tot_cnt = len(kept_keys)
    return (
        np.ascontiguousarray(b_edges[keep], dtype=np.int32),
        np.ascontiguousarray(b_final[keep], dtype=np.float64),
        tot_cnt,
        lin_cnt,
        tot_cnt - lin_cnt,
    )
