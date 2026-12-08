# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure NumPy 2D cross-section kernel (no bpy dependency).

Handles symmetric coplanar caps, bidirectional open/closed chain separation,
planar-nesting winding-independent areas, and local segment welding tolerances.
"""

import math
import numpy as np

from .refusal_codes import RefusalError

_AXIS_MAP = {'X': (0, 1, 2), 'Y': (1, 2, 0), 'Z': (2, 0, 1)}


def _quant_key(pt, inv_eps):
    return (int(round(pt[0] * inv_eps)), int(round(pt[1] * inv_eps)))


def _point_in_poly_2d(px, py, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > py) != (y1 > py):
            if px < x0 + (py - y0) * (x1 - x0) / (y1 - y0):
                inside = not inside
    return inside


def _loop_signed_area(loop):
    n = len(loop)
    if n < 3:
        return 0.0
    return 0.5 * sum(loop[i][0] * loop[(i + 1) % n][1] - loop[(i + 1) % n][0] * loop[i][1] for i in range(n))


def _loop_perimeter(loop, closed=True):
    n = len(loop)
    if n < 2:
        return 0.0
    end = n if closed else n - 1
    return sum(math.hypot(loop[(i + 1) % n][0] - loop[i][0], loop[(i + 1) % n][1] - loop[i][1]) for i in range(end))


def _chain_segments_bidirectional(segments, eps=1e-6):
    """Chain 2D segments into (closed_loops, open_chains) with bidirectional adjacency and degree-1 starts."""
    if not segments:
        return [], []
    inv_eps = 1.0 / max(eps, 1e-12)
    dedup, seen_undir = [], set()
    for p0, p1 in segments:
        if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) <= eps * 0.5:
            continue
        k0, k1 = _quant_key(p0, inv_eps), _quant_key(p1, inv_eps)
        if k0 == k1:
            continue
        ukey = (k0, k1) if k0 < k1 else (k1, k0)
        if ukey in seen_undir:
            continue
        seen_undir.add(ukey)
        dedup.append((k0, k1, p0, p1))
    if not dedup:
        return [], []

    adj = {}
    for idx, (k0, k1, p0, p1) in enumerate(dedup):
        adj.setdefault(k0, []).append((idx, k1, p1))
        adj.setdefault(k1, []).append((idx, k0, p0))

    used = [False] * len(dedup)
    closed_loops, open_chains = [], []

    # 1. Start open chains at degree-1 vertices so no open polyline splits at a middle segment.
    for start_key, neighbors in adj.items():
        if len(neighbors) != 1:
            continue
        seg_idx, nxt_key, nxt_pt = neighbors[0]
        if used[seg_idx]:
            continue
        used[seg_idx] = True
        k0, _k1, p0, p1 = dedup[seg_idx]
        chain = [p0 if start_key == k0 else p1, nxt_pt]
        cur_key = nxt_key
        while True:
            nxt_edge = next((c for c in adj.get(cur_key, ()) if not used[c[0]]), None)
            if nxt_edge is None:
                break
            used[nxt_edge[0]] = True
            chain.append(nxt_edge[2])
            cur_key = nxt_edge[1]
            if cur_key == start_key:
                break
        if cur_key == start_key and len(chain) >= 4:
            chain.pop()
            closed_loops.append([[float(x), float(y)] for x, y in chain])
        elif len(chain) >= 2:
            open_chains.append([[float(x), float(y)] for x, y in chain])

    # 2. Trace remaining unused segments (cycles or branches), walking both forward and backward.
    for seg_idx, (k0, k1, p0, p1) in enumerate(dedup):
        if used[seg_idx]:
            continue
        used[seg_idx] = True
        keys, pts = [k0, k1], [p0, p1]
        while True:
            if keys[-1] == keys[0] and len(keys) >= 4:
                break
            nxt_edge = next((c for c in adj.get(keys[-1], ()) if not used[c[0]]), None)
            if nxt_edge is None:
                break
            used[nxt_edge[0]] = True
            keys.append(nxt_edge[1])
            pts.append(nxt_edge[2])
        if keys[-1] != keys[0]:
            while True:
                if keys[0] == keys[-1] and len(keys) >= 4:
                    break
                nxt_edge = next((c for c in adj.get(keys[0], ()) if not used[c[0]]), None)
                if nxt_edge is None:
                    break
                used[nxt_edge[0]] = True
                keys.insert(0, nxt_edge[1])
                pts.insert(0, nxt_edge[2])
        if keys[0] == keys[-1] and len(pts) >= 4:
            pts.pop()
            closed_loops.append([[float(x), float(y)] for x, y in pts])
        elif len(pts) >= 2:
            open_chains.append([[float(x), float(y)] for x, y in pts])
    return closed_loops, open_chains


def _nested_area(closed_loops):
    """Winding-order-independent planar area via even-odd nesting (disjoint shells add, holes subtract)."""
    if not closed_loops:
        return 0.0
    abs_areas = [abs(_loop_signed_area(loop)) for loop in closed_loops]
    total = 0.0
    for i, loop in enumerate(closed_loops):
        px, py = loop[0]
        depth = sum(
            1 for j, other in enumerate(closed_loops)
            if i != j and abs_areas[j] > abs_areas[i] and _point_in_poly_2d(px, py, other)
        )
        total += abs_areas[i] if (depth % 2 == 0) else -abs_areas[i]
    return max(0.0, total)


def _empty_section(axis_up, coord):
    return {
        'axis': axis_up, 'coord': coord, 'loops': [], 'loop_count': 0,
        'open_chains': [], 'open_chain_count': 0, 'closed': True,
        'area': 0.0, 'perimeter': 0.0, '_raw_area': 0.0, '_raw_perimeter': 0.0,
        'bbox_min': None, 'bbox_max': None, 'size': [0.0, 0.0],
    }


def mesh_section_triangles(triangles, axis='Z', coord=0.0):
    """Exact 2D cross-section of world triangles along axis ('X'|'Y'|'Z') at coord."""
    axis_up = str(axis).upper()
    if axis_up not in _AXIS_MAP:
        raise RefusalError("mesh_section axis must be 'X', 'Y' or 'Z'", code='VALIDATION')
    coord = float(coord)
    if not math.isfinite(coord):
        raise RefusalError('mesh_section coord must be finite', code='VALIDATION')
    w, u, v = _AXIS_MAP[axis_up]
    tris = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    if len(tris) == 0:
        return _empty_section(axis_up, coord)
    if not np.isfinite(tris).all():
        raise RefusalError('mesh_section encountered non-finite triangle coordinates', code='VALIDATION')

    d = tris[:, :, w] - coord
    plane_eps = max(1e-9, 1e-7 * max(abs(coord), 1.0))
    pos, neg = d > plane_eps, d < -plane_eps
    on_p = ~(pos | neg)

    segments = []
    on_edge_scale = max(float(np.abs(tris[:, :, u]).max()), float(np.abs(tris[:, :, v]).max()), 1.0)
    on_inv_eps = 1.0 / max(1e-9, 1e-7 * on_edge_scale)
    on_edges = {}

    def _note_on_edge(pa, pb, role):
        p0, p1 = (float(pa[u]), float(pa[v])), (float(pb[u]), float(pb[v]))
        ka, kb = _quant_key(p0, on_inv_eps), _quant_key(p1, on_inv_eps)
        if ka == kb:
            return
        ukey = (ka, kb) if ka < kb else (kb, ka)
        rec = on_edges.get(ukey)
        if rec is None:
            rec = on_edges[ukey] = [0, False, False, p0, p1]
        if role == 0:
            rec[0] += 1
        elif role > 0:
            rec[1] = True
        else:
            rec[2] = True

    n_pos, n_neg, n_on = pos.sum(axis=1), neg.sum(axis=1), on_p.sum(axis=1)

    for ti in np.flatnonzero((n_pos > 0) & (n_neg > 0)).tolist():
        tri, dv = tris[ti], d[ti]
        if n_on[ti] == 1:
            o = int(np.argmax(on_p[ti]))
            a, b = (o + 1) % 3, (o + 2) % 3
            hit = tri[a] + (-dv[a] / (dv[b] - dv[a])) * (tri[b] - tri[a])
            segments.append(((float(tri[o][u]), float(tri[o][v])), (float(hit[u]), float(hit[v]))))
        elif n_pos[ti] == 2:
            p = int(np.argmax(neg[ti]))
            q, r = (p + 1) % 3, (p + 2) % 3
            start = tri[r] + (-dv[r] / (dv[p] - dv[r])) * (tri[p] - tri[r])
            end = tri[p] + (-dv[p] / (dv[q] - dv[p])) * (tri[q] - tri[p])
            segments.append(((float(start[u]), float(start[v])), (float(end[u]), float(end[v]))))
        else:
            p = int(np.argmax(pos[ti]))
            q, r = (p + 1) % 3, (p + 2) % 3
            start = tri[p] + (-dv[p] / (dv[q] - dv[p])) * (tri[q] - tri[p])
            end = tri[r] + (-dv[r] / (dv[p] - dv[r])) * (tri[p] - tri[r])
            segments.append(((float(start[u]), float(start[v])), (float(end[u]), float(end[v]))))

    for ti in np.flatnonzero(n_on == 3).tolist():
        tri = tris[ti]
        _note_on_edge(tri[0], tri[1], 0)
        _note_on_edge(tri[1], tri[2], 0)
        _note_on_edge(tri[2], tri[0], 0)

    for ti in np.flatnonzero(n_on == 2).tolist():
        tri = tris[ti]
        off = int(np.argmin(on_p[ti]))
        _note_on_edge(tri[(off + 1) % 3], tri[(off + 2) % 3], 1 if pos[ti, off] else -1)

    for cop_cnt, has_pos, has_neg, p0, p1 in on_edges.values():
        if cop_cnt == 1 or (cop_cnt == 0 and has_pos and has_neg):
            segments.append((p0, p1))

    if not segments:
        return _empty_section(axis_up, coord)

    seg_lens = [math.hypot(p1[0] - p0[0], p1[1] - p0[1]) for p0, p1 in segments]
    nonzero_lens = [l for l in seg_lens if l > 0.0]
    min_len = min(nonzero_lens) if nonzero_lens else 1e-6
    seg_xs = [p[0] for seg in segments for p in seg]
    seg_ys = [p[1] for seg in segments for p in seg]
    local_span = max(max(seg_xs) - min(seg_xs), max(seg_ys) - min(seg_ys), min_len)
    chain_eps = max(1e-12, min(1e-6 * local_span, 0.1 * min_len))
    closed_loops, open_chains = _chain_segments_bidirectional(segments, eps=chain_eps)
    if not closed_loops and not open_chains:
        return _empty_section(axis_up, coord)

    raw_area = _nested_area(closed_loops)
    raw_perim = (sum(_loop_perimeter(loop, closed=True) for loop in closed_loops)
                 + sum(_loop_perimeter(ch, closed=False) for ch in open_chains))
    all_pts = [pt for group in (closed_loops, open_chains) for chain in group for pt in chain]
    us, vs = [pt[0] for pt in all_pts], [pt[1] for pt in all_pts]
    bmin_raw, bmax_raw = [min(us), min(vs)], [max(us), max(vs)]
    return {
        'axis': axis_up, 'coord': coord,
        'loops': [[[round(x, 7), round(y, 7)] for x, y in loop] for loop in closed_loops],
        'loop_count': len(closed_loops),
        'open_chains': [[[round(x, 7), round(y, 7)] for x, y in ch] for ch in open_chains],
        'open_chain_count': len(open_chains),
        'closed': len(open_chains) == 0,
        'area': round(float(raw_area), 7),
        'perimeter': round(float(raw_perim), 7),
        '_raw_area': float(raw_area),
        '_raw_perimeter': float(raw_perim),
        'bbox_min': [round(bmin_raw[0], 7), round(bmin_raw[1], 7)],
        'bbox_max': [round(bmax_raw[0], 7), round(bmax_raw[1], 7)],
        'size': [round(bmax_raw[0] - bmin_raw[0], 7), round(bmax_raw[1] - bmin_raw[1], 7)],
    }
