# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Sugiyama left-to-right layered DAG layout solver (NO_NUMPY_OK).

Computes zero-overlap left-to-right ``(x, y)`` visual top-left box coordinates with:
- Longest-path Kahn layering and deterministic cycle breaking
- Primary source left-pinning (exempt from ALAP) and sink/output right-alignment
- ALAP short-branch pulling beside target nodes
- 4-pass normalized, socket-order-aware barycenter crossing reduction
- Size-aware X packing and exact L2-optimal Pool-Adjacent-Violators (PAV) centered Y packing
  with bidirectional socket-target Y alignment (zero fan-in vertical droop, strict zero overlap)
- O(E) component bucketing, weakly connected component stacking, and isolated-node grids
"""

from collections import defaultdict, deque

DEFAULT_X_GAP = 90.0
DEFAULT_Y_GAP = 44.0
DEFAULT_COMPONENT_GAP = 88.0


def _parse_edges(id_set, edges):
    """Normalize edges of shape ``(u, v)`` or ``(u, v, out_frac, in_frac)``."""
    valid = []
    for item in edges:
        if len(item) >= 4:
            u, v, of, inf = item[0], item[1], float(item[2]), float(item[3])
        else:
            u, v, of, inf = item[0], item[1], 0.5, 0.5
        if u in id_set and v in id_set and u != v:
            valid.append((u, v, of, inf))
    return valid


def _socket_y(y_top, height, frac):
    """Approximate vertical Y coordinate of a socket at ``frac`` in ``[0, 1]`` on a node box."""
    inner = max(0.0, float(height) - 58.0)
    return float(y_top) - (30.0 + max(0.0, min(1.0, float(frac))) * inner)


def _pav_pack_column(desired, heights, y_gap):
    """Minimum-displacement zero-overlap vertical packing via Pool Adjacent Violators (PAV).

    Solves ``min sum((y_i - desired_i)^2)`` subject to ``y_i <= y_{i-1} - heights[i-1] - y_gap``
    in ``O(m)`` time, keeping multi-input fan-in columns centered around their target sockets with
    zero downward droop and strict non-overlap.
    """
    m = len(desired)
    if m <= 1:
        return list(desired)
    gap = float(y_gap)
    offsets = [0.0] * m
    for i in range(1, m):
        offsets[i] = offsets[i - 1] + float(heights[i - 1]) + gap
    # Variable substitution z_i = y_i + offsets[i] turns separation constraints into z_0 >= z_1 >= ... >= z_{m-1}.
    blocks = []  # [start_idx, end_idx, sum_val, count]
    for i in range(m):
        val = float(desired[i]) + offsets[i]
        blocks.append([i, i, val, 1])
        while len(blocks) >= 2:
            prev, cur = blocks[-2], blocks[-1]
            if (prev[2] / prev[3]) < (cur[2] / cur[3]):
                prev[1] = cur[1]
                prev[2] += cur[2]
                prev[3] += cur[3]
                blocks.pop()
            else:
                break
    placed = [0.0] * m
    for start, end, total, count in blocks:
        mean_z = total / count
        for i in range(start, end + 1):
            placed[i] = mean_z - offsets[i]
    # Defensive clamp against floating-point rounding drift.
    for i in range(1, m):
        limit = placed[i - 1] - float(heights[i - 1]) - gap
        if placed[i] > limit:
            placed[i] = limit
    return placed


def _layout_connected_component(
    comp_ids,
    comp_edges,
    *,
    source_ids,
    sink_ids,
    node_sizes,
    col_step,
    row_step,
    x_gap,
    y_gap,
    pull_inputs_right,
):
    """Compute left-to-right non-overlapping layout for one weakly connected component."""
    orig_rank = {nid: i for i, nid in enumerate(comp_ids)}
    preds = defaultdict(list)
    succs = defaultdict(list)
    in_edge_info = defaultdict(list)
    out_edge_info = defaultdict(list)
    indeg = {nid: 0 for nid in comp_ids}

    for u, v, of, inf in comp_edges:
        in_edge_info[v].append((u, of, inf))
        out_edge_info[u].append((v, of, inf))
        if v not in succs[u]:
            succs[u].append(v)
            preds[v].append(u)
            indeg[v] += 1

    # 1. Longest-path Kahn layering with deterministic cycle breaking
    layers = {nid: 0 for nid in comp_ids}
    q = deque(nid for nid in comp_ids if indeg[nid] == 0)
    visited = set()
    topo = []
    rem_deg = dict(indeg)
    dag_succs = defaultdict(list)
    while len(visited) < len(comp_ids):
        if not q:
            nxt = min((nid for nid in comp_ids if nid not in visited), key=lambda k: (rem_deg[k], orig_rank[k]))
            q.append(nxt)
        u = q.popleft()
        if u in visited:
            continue
        visited.add(u)
        topo.append(u)
        for v in succs[u]:
            if v in visited:
                continue
            dag_succs[u].append(v)
            if layers[v] < layers[u] + 1:
                layers[v] = layers[u] + 1
            rem_deg[v] = max(0, rem_deg[v] - 1)
            if rem_deg[v] == 0:
                q.append(v)

    max_l = max(layers.values()) if layers else 0
    for nid in comp_ids:
        if nid in sink_ids and not dag_succs[nid]:
            layers[nid] = max_l

    # 2. ALAP input pulling: place short internal branches beside target nodes while pinning primary sources left
    if pull_inputs_right and max_l >= 2:
        for u in reversed(topo):
            if u in source_ids:
                continue
            ds = dag_succs[u]
            if ds:
                target = min(layers[v] for v in ds) - 1
                if target > layers[u]:
                    layers[u] = target
        min_l = min(layers.values())
        if min_l > 0:
            for nid in comp_ids:
                layers[nid] -= min_l
            max_l = max(layers.values())

    cols = [[] for _ in range(max_l + 1)]
    for nid in comp_ids:
        cols[layers[nid]].append(nid)

    # 3. Normalized socket-order-aware Sugiyama crossing reduction (4 forward + backward passes)
    order_idx = {nid: i for col in cols for i, nid in enumerate(col)}
    col_lens = [max(1, len(col)) for col in cols]
    for _ in range(4):
        for l_i in range(1, len(cols)):
            def _pred_key(nid):
                vals = [
                    (order_idx[u] + 0.5 + 0.4 * (of - 0.5)) / col_lens[layers[u]]
                    for u, of, _inf in in_edge_info[nid] if layers[u] < layers[nid]
                ]
                mean_v = (sum(vals) / len(vals)) if vals else (order_idx[nid] + 0.5) / col_lens[l_i]
                in_f = min((inf for u, _of, inf in in_edge_info[nid] if layers[u] < layers[nid]), default=0.5)
                return (mean_v, in_f, orig_rank[nid])
            cols[l_i].sort(key=_pred_key)
            for idx, nid in enumerate(cols[l_i]):
                order_idx[nid] = idx
        for l_i in range(len(cols) - 2, -1, -1):
            def _succ_key(nid):
                vals = [
                    (order_idx[v] + 0.5 + 0.4 * (inf - 0.5)) / col_lens[layers[v]]
                    for v, _of, inf in out_edge_info[nid] if layers[v] > layers[nid]
                ]
                mean_v = (sum(vals) / len(vals)) if vals else (order_idx[nid] + 0.5) / col_lens[l_i]
                out_f = min((of for v, of, _inf in out_edge_info[nid] if layers[v] > layers[nid]), default=0.5)
                return (mean_v, out_f, orig_rank[nid])
            cols[l_i].sort(key=_succ_key)
            for idx, nid in enumerate(cols[l_i]):
                order_idx[nid] = idx

    # 4. Size-aware horizontal X & PAV centered vertical Y packing (strict zero overlap, zero droop)
    if node_sizes is None:
        positions = {}
        for l_i, col in enumerate(cols):
            x = float(l_i) * float(col_step)
            y_top = 0.5 * (len(col) - 1) * float(row_step)
            for r_i, nid in enumerate(col):
                positions[nid] = (round(x, 1), round(y_top - r_i * float(row_step), 1))
        ymin = min((y for _, y in positions.values()), default=0.0) - float(row_step) * 0.5
        ymax = max((y for _, y in positions.values()), default=0.0) + float(row_step) * 0.5
        return positions, layers, cols, (ymin, ymax)

    col_x = []
    cur_x = 0.0
    for col in cols:
        col_x.append(cur_x)
        col_w = max((node_sizes[nid][0] for nid in col), default=140.0)
        cur_x += col_w + float(x_gap)

    y_pos = {}
    for col in cols:
        total_h = sum(node_sizes[nid][1] for nid in col) + float(y_gap) * max(0, len(col) - 1)
        cursor_y = 0.5 * total_h
        for nid in col:
            y_pos[nid] = cursor_y
            cursor_y -= node_sizes[nid][1] + float(y_gap)

    def _align_column(col, l_i, *, direction):
        if not col:
            return
        desired = []
        heights = [node_sizes[nid][1] for nid in col]
        for nid, h in zip(col, heights):
            targets = []
            if direction in ("right", "both"):
                for v, of, inf in out_edge_info[nid]:
                    if layers[v] > l_i:
                        ty = _socket_y(y_pos[v], node_sizes[v][1], inf)
                        targets.append(ty + (30.0 + of * max(0.0, h - 58.0)))
            if direction in ("left", "both") or (direction == "right" and not targets):
                for u, of, inf in in_edge_info[nid]:
                    if layers[u] < l_i:
                        sy = _socket_y(y_pos[u], node_sizes[u][1], of)
                        targets.append(sy + (30.0 + inf * max(0.0, h - 58.0)))
            desired.append((sum(targets) / len(targets)) if targets else y_pos[nid])
        for nid, py in zip(col, _pav_pack_column(desired, heights, y_gap)):
            y_pos[nid] = py

    # Bidirectional PAV passes align fan-in inputs to target sockets AND center downstream nodes cleanly
    for _ in range(2):
        for l_i in range(len(cols) - 2, -1, -1):
            _align_column(cols[l_i], l_i, direction="right")
        for l_i in range(1, len(cols)):
            _align_column(cols[l_i], l_i, direction="left")
    for l_i in range(len(cols) - 2, -1, -1):
        _align_column(cols[l_i], l_i, direction="both")

    positions = {}
    ymin, ymax = float("inf"), float("-inf")
    for l_i, col in enumerate(cols):
        x = col_x[l_i]
        for nid in col:
            y = y_pos[nid]
            h = node_sizes[nid][1]
            positions[nid] = (round(x, 1), round(y, 1))
            ymin = min(ymin, y - h)
            ymax = max(ymax, y)
    if ymin == float("inf"):
        ymin, ymax = 0.0, 0.0
    return positions, layers, cols, (ymin, ymax)


def compute_dag_layout(
    node_ids,
    edges,
    *,
    col_step=290.0,
    row_step=230.0,
    node_sizes=None,
    source_ids=None,
    sink_ids=None,
    x_gap=DEFAULT_X_GAP,
    y_gap=DEFAULT_Y_GAP,
    component_gap=DEFAULT_COMPONENT_GAP,
    pull_inputs_right=True,
):
    """Compute non-overlapping left-to-right layered ``(x, y)`` positions for any directed graph."""
    ids = list(dict.fromkeys(node_ids))
    if not ids:
        return {"positions": {}, "layers": {}, "columns": [], "long_edges": [], "backward_links": 0}

    id_set = set(ids)
    orig_rank = {nid: i for i, nid in enumerate(ids)}
    sources = set(source_ids or ())
    sinks = set(sink_ids or ())
    valid_edges = _parse_edges(id_set, edges)

    adj = defaultdict(set)
    for u, v, _of, _inf in valid_edges:
        adj[u].add(v)
        adj[v].add(u)

    seen = set()
    connected_comps = []
    isolated = []
    for nid in ids:
        if nid in seen:
            continue
        if not adj[nid]:
            seen.add(nid)
            isolated.append(nid)
            continue
        comp = []
        stack = [nid]
        seen.add(nid)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb in adj[cur]:
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        comp.sort(key=lambda k: orig_rank[k])
        connected_comps.append(comp)

    connected_comps.sort(key=lambda c: (0 if any(n in sinks for n in c) else 1, -len(c), orig_rank[c[0]]))

    # O(E) edge bucketing by component index
    comp_of = {nid: ci for ci, comp in enumerate(connected_comps) for nid in comp}
    edges_by_comp = [[] for _ in range(len(connected_comps))]
    for edge in valid_edges:
        ci = comp_of.get(edge[0])
        if ci is not None and comp_of.get(edge[1]) == ci:
            edges_by_comp[ci].append(edge)

    positions, all_layers, merged_cols, long_edges = {}, {}, [], []
    backward_links = 0
    prev_ymin = None
    for ci, comp in enumerate(connected_comps):
        cedges = edges_by_comp[ci]
        c_pos, c_layers, c_cols, (cy_min, cy_max) = _layout_connected_component(
            comp, cedges, source_ids=sources, sink_ids=sinks, node_sizes=node_sizes,
            col_step=col_step, row_step=row_step, x_gap=x_gap, y_gap=y_gap,
            pull_inputs_right=pull_inputs_right,
        )
        shift_y = 0.0 if prev_ymin is None else (prev_ymin - float(component_gap) - cy_max)
        for nid, (x, y) in c_pos.items():
            positions[nid] = (round(x, 1), round(y + shift_y, 1))
        prev_ymin = cy_min + shift_y
        all_layers.update(c_layers)
        while len(merged_cols) < len(c_cols):
            merged_cols.append([])
        for l_i, col in enumerate(c_cols):
            merged_cols[l_i].extend(col)
        seen_long = set()
        for u, v, _of, _inf in cedges:
            if positions[u][0] >= positions[v][0]:
                backward_links += 1
            span = c_layers[v] - c_layers[u]
            if span >= 2 and (u, v) not in seen_long:
                seen_long.add((u, v))
                long_edges.append((u, v, span))

    if isolated:
        max_per_row = 4 if len(isolated) > 5 else len(isolated)
        cur_top = 0.0 if prev_ymin is None else (prev_ymin - float(component_gap))
        row_start = 0
        while row_start < len(isolated):
            chunk = isolated[row_start:row_start + max_per_row]
            cur_x, row_h = 0.0, 0.0
            for idx, nid in enumerate(chunk):
                w, h = (node_sizes[nid] if node_sizes is not None
                        else (float(col_step) - float(x_gap), float(row_step) - float(y_gap)))
                positions[nid] = (round(cur_x, 1), round(cur_top, 1))
                all_layers[nid] = idx
                while len(merged_cols) <= idx:
                    merged_cols.append([])
                merged_cols[idx].append(nid)
                cur_x += w + float(x_gap)
                row_h = max(row_h, h)
            cur_top -= row_h + float(y_gap)
            row_start += max_per_row

    return {
        "positions": positions,
        "layers": all_layers,
        "columns": merged_cols,
        "long_edges": long_edges,
        "backward_links": backward_links,
    }
