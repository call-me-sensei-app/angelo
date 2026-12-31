# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy open-boundary chain extraction, live ease % telemetry & mutual-best matching-seam suggestions."""

import math

from .spec import EASE_AMBER_PCT, EASE_GREEN_PCT


def extract_boundary_chains(verts, faces, *, corner_deg=55.0):
    """Extract directed open-boundary vertex chains split at sharp corners (> ``corner_deg``)."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    if len(v) == 0 or not faces:
        return []

    edge_count = {}
    directed_edges = {}
    for poly in faces:
        m = len(poly)
        if m < 3:
            continue
        for i in range(m):
            a, b = int(poly[i]), int(poly[(i + 1) % m])
            ek = (a, b) if a < b else (b, a)
            edge_count[ek] = edge_count.get(ek, 0) + 1
            directed_edges[ek] = (a, b)

    # Build adjacency strictly over boundary edges (incident to exactly 1 face).
    adj = {}
    for ek, cnt in edge_count.items():
        if cnt != 1:
            continue
        a, b = directed_edges[ek]
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)

    if not adj:
        return []

    # Trace maximal boundary loops / polylines deterministically.
    visited_edges = set()
    raw_loops = []
    for start in sorted(adj.keys()):
        for nxt in sorted(adj[start]):
            ek = (start, nxt) if start < nxt else (nxt, start)
            if ek in visited_edges:
                continue
            loop = [start, nxt]
            visited_edges.add(ek)
            cur = nxt
            prev = start
            while True:
                nbrs = [n for n in sorted(adj.get(cur, ())) if n != prev]
                picked = None
                for cand in nbrs:
                    cek = (cur, cand) if cur < cand else (cand, cur)
                    if cek not in visited_edges:
                        picked = cand
                        visited_edges.add(cek)
                        break
                if picked is None:
                    break
                loop.append(picked)
                if picked == start:
                    break
                prev, cur = cur, picked
            raw_loops.append(loop)

    cos_thresh = math.cos(math.radians(float(corner_deg)))
    chains = []
    cid = 0
    for loop in raw_loops:
        closed = len(loop) >= 4 and loop[0] == loop[-1]
        pts = loop[:-1] if closed else list(loop)
        n = len(pts)
        if n < 2:
            continue
        corners = []
        for idx in range(n):
            if not closed and (idx == 0 or idx == n - 1):
                corners.append(idx)
                continue
            p_prev = v[pts[(idx - 1) % n]]
            p_cur = v[pts[idx]]
            p_next = v[pts[(idx + 1) % n]]
            d1 = p_cur - p_prev
            d2 = p_next - p_cur
            l1, l2 = float(np.linalg.norm(d1)), float(np.linalg.norm(d2))
            if l1 < 1e-9 or l2 < 1e-9:
                continue
            cos_a = float(np.dot(d1, d2)) / (l1 * l2)
            if cos_a < cos_thresh:
                corners.append(idx)
        if not corners:
            sub = pts + ([pts[0]] if closed else [])
            chains.append({"chain_id": cid, "verts": sub})
            cid += 1
            continue
        if closed:
            for ci in range(len(corners)):
                a0 = corners[ci]
                a1 = corners[(ci + 1) % len(corners)]
                if a1 > a0:
                    sub = pts[a0:a1 + 1]
                else:
                    sub = pts[a0:] + pts[:a1 + 1]
                if len(sub) >= 2:
                    chains.append({"chain_id": cid, "verts": sub})
                    cid += 1
        else:
            for ci in range(len(corners) - 1):
                sub = pts[corners[ci]:corners[ci + 1] + 1]
                if len(sub) >= 2:
                    chains.append({"chain_id": cid, "verts": sub})
                    cid += 1

    # Annotate arc length & centroid for each chain.
    out = []
    for ch in chains:
        vs = ch["verts"]
        p = v[vs]
        seg_lens = np.linalg.norm(np.diff(p, axis=0), axis=1)
        arc_m = float(np.sum(seg_lens))
        if arc_m < 1e-4:
            continue
        out.append({
            "chain_id": ch["chain_id"],
            "verts": vs,
            "length_mm": round(arc_m * 1000.0, 2),
            "length_m": arc_m,
            "centroid": p.mean(axis=0),
            "endpoints": (p[0], p[-1]),
        })
    return out


def _resample_chain(pts, n_samples=16):
    import numpy as np

    diffs = np.diff(pts, axis=0)
    lens = np.linalg.norm(diffs, axis=1)
    cum = np.concatenate([[0.0], np.cumsum(lens)])
    total = float(cum[-1])
    if total < 1e-9:
        return np.repeat(pts[:1], n_samples, axis=0)
    ts = np.linspace(0.0, total, int(n_samples))
    out = np.empty((int(n_samples), 3), dtype=np.float64)
    for d in range(3):
        out[:, d] = np.interp(ts, cum, pts[:, d])
    return out


def compute_seam_ease_metrics(verts, chain_a, chain_b, *, reversed_b=False, planned_ba_ratio=1.0):
    """Compute exact arc-length ease %, band status (GREEN/AMBER/RED), and arc-length tie pairs."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    va = list(chain_a)
    vb = list(reversed(chain_b)) if reversed_b else list(chain_b)
    if len(va) < 2 or len(vb) < 2:
        raise ValueError("Both seam chains require at least 2 vertices")

    pa, pb = v[va], v[vb]
    da = np.linalg.norm(np.diff(pa, axis=0), axis=1)
    db = np.linalg.norm(np.diff(pb, axis=0), axis=1)
    ca = np.concatenate([[0.0], np.cumsum(da)])
    cb = np.concatenate([[0.0], np.cumsum(db)])
    la = max(1e-9, float(ca[-1]))
    lb = max(1e-9, float(cb[-1]))

    ease_pct = 100.0 * ((lb / la) - 1.0)
    planned_ease_pct = 100.0 * (float(planned_ba_ratio) - 1.0)
    dev_pct = ease_pct - planned_ease_pct
    abs_dev = abs(dev_pct)
    if abs_dev <= EASE_GREEN_PCT:
        band = "GREEN"
    elif abs_dev <= EASE_AMBER_PCT:
        band = "AMBER"
    else:
        band = "RED"

    # Build normalized arc-length tie vertex pairs (denser side drives tie count).
    na, nb = ca / la, cb / lb
    pairs = []
    if len(va) >= len(vb):
        for i, ta in enumerate(na):
            j = int(np.argmin(np.abs(nb - ta)))
            pairs.append((int(va[i]), int(vb[j])))
    else:
        for j, tb in enumerate(nb):
            i = int(np.argmin(np.abs(na - tb)))
            pairs.append((int(va[i]), int(vb[j])))
    dists = np.linalg.norm(v[[p[0] for p in pairs]] - v[[p[1] for p in pairs]], axis=1)
    return {
        "length_a_mm": round(la * 1000.0, 2),
        "length_b_mm": round(lb * 1000.0, 2),
        "residual_mm": round((lb - la) * 1000.0, 2),
        "ease_pct": round(ease_pct, 2),
        "planned_ease_pct": round(planned_ease_pct, 2),
        "ease_deviation_pct": round(dev_pct, 2),
        "ease_band": band,
        "reversed": bool(reversed_b),
        "mean_gap_mm": round(float(np.mean(dists)) * 1000.0, 2),
        "max_gap_mm": round(float(np.max(dists)) * 1000.0, 2),
        "seam_pairs": pairs,
    }


def _vertex_components(n_verts, faces):
    parent = list(range(n_verts))

    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for poly in faces:
        if not poly:
            continue
        r0 = _find(int(poly[0]))
        for vi in poly[1:]:
            rv = _find(int(vi))
            if rv != r0:
                parent[rv] = r0
    return [_find(i) for i in range(n_verts)]


def suggest_matching_seams(verts, faces, *, max_ease_pct=35.0, max_gap_m=0.45, max_suggestions=16,
                           same_component=False):
    """Rank and return mutual-best matching open-border seam candidates with ease & ambiguity flags."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    chains = extract_boundary_chains(v, faces)
    if len(chains) < 2:
        return []
    comps = _vertex_components(len(v), faces)
    for ch in chains:
        ch["comp"] = comps[ch["verts"][0]]
        ch["sample_fwd"] = _resample_chain(v[ch["verts"]], 16)
        ch["sample_rev"] = ch["sample_fwd"][::-1]

    candidates = []
    for i in range(len(chains)):
        ca = chains[i]
        for j in range(i + 1, len(chains)):
            cb = chains[j]
            if not same_component and ca["comp"] == cb["comp"]:
                continue
            la, lb = ca["length_m"], cb["length_m"]
            ease_abs = abs(100.0 * (lb / max(1e-9, la) - 1.0))
            if ease_abs > float(max_ease_pct):
                continue
            df = float(np.mean(np.linalg.norm(ca["sample_fwd"] - cb["sample_fwd"], axis=1)))
            dr = float(np.mean(np.linalg.norm(ca["sample_fwd"] - cb["sample_rev"], axis=1)))
            rev = dr < df
            mean_gap = dr if rev else df
            if mean_gap > float(max_gap_m):
                continue
            # Check anti-twist: endpoint distance should not exceed midpoint distance dramatically.
            sb = cb["sample_rev"] if rev else cb["sample_fwd"]
            ep_gap = 0.5 * (
                float(np.linalg.norm(ca["sample_fwd"][0] - sb[0]))
                + float(np.linalg.norm(ca["sample_fwd"][-1] - sb[-1]))
            )
            # Lower score is better: combine spatial gap, length mismatch, and endpoint twist.
            score = mean_gap * 4.0 + (ease_abs / 100.0) * 1.5 + max(0.0, ep_gap - mean_gap * 1.35) * 2.0
            metrics = compute_seam_ease_metrics(v, ca["verts"], cb["verts"], reversed_b=rev)
            candidates.append({
                "chain_a_id": ca["chain_id"],
                "chain_b_id": cb["chain_id"],
                "verts_a": ca["verts"],
                "verts_b": cb["verts"],
                "score": round(score, 4),
                **metrics,
            })

    if not candidates:
        return []

    # Mutual-best preference + ambiguity flagging when runner-up is within 15% score margin.
    best_for = {}
    second_for = {}
    for cand in sorted(candidates, key=lambda c: (c["score"], c["chain_a_id"], c["chain_b_id"])):
        for cid in (cand["chain_a_id"], cand["chain_b_id"]):
            if cid not in best_for:
                best_for[cid] = cand
            elif cid not in second_for:
                second_for[cid] = cand

    selected = []
    used = set()
    for cand in sorted(candidates, key=lambda c: (c["score"], c["chain_a_id"], c["chain_b_id"])):
        a_id, b_id = cand["chain_a_id"], cand["chain_b_id"]
        if a_id in used or b_id in used:
            continue
        is_mutual = (best_for.get(a_id) is cand and best_for.get(b_id) is cand)
        amb = False
        for cid in (a_id, b_id):
            sec = second_for.get(cid)
            if sec is not None and sec is not cand and sec["score"] <= cand["score"] * 1.15 + 0.02:
                amb = True
        entry = dict(cand)
        entry["mutual_best"] = bool(is_mutual)
        entry["ambiguous"] = bool(amb)
        selected.append(entry)
        used.add(a_id)
        used.add(b_id)
        if len(selected) >= int(max_suggestions):
            break
    return selected
