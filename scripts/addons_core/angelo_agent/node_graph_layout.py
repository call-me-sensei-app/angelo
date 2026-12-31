# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Size-aware, zero-overlap left-to-right Node Editor layout orchestration (NO_NUMPY_OK).

Combines Blender 5.3.1 anchor-aware bounds (``node_graph_bounds``) with the pure-Python
Sugiyama DAG solver (``node_graph_layout_dag``): primary source pinning, Geometry Nodes zone
interior grouping, recursive ``NodeFrame`` preservation (``shrink=False``, ``label_size``, empty
frames), obstacle-aware ``selected_only`` arrangement, and rigid sub-block local placement.
"""

from collections import defaultdict, deque

from .node_graph_bounds import (  # noqa: F401  (re-exported for callers & tests)
    EXCLUDED_TREE_TYPES,
    LAYOUTABLE_TREE_TYPES,
    MULTI_CONSUMER_SOURCE_TYPES,
    SINK_NODE_TYPES,
    SOURCE_NODE_TYPES,
    _ZONE_PADDING,
    box_top_left_to_location,
    current_ui_scale,
    estimate_node_size,
    find_collision_free_shift,
    find_overlaps,
    frame_padding,
    has_any_overlap,
    has_zero_stacked_linked_nodes,
    is_degenerate_or_overlapping,
    is_layoutable_tree,
    node_bounds_offsets,
    node_location_abs,
    node_rect,
    rects_overlap,
    set_node_location_abs,
)
from .node_graph_layout_dag import DEFAULT_COMPONENT_GAP, DEFAULT_X_GAP, DEFAULT_Y_GAP, compute_dag_layout


def _socket_frac(sockets, target):
    visible = [s for s in sockets if getattr(s, "enabled", True) and not getattr(s, "hide", False)]
    if not visible:
        return 0.5
    tid = getattr(target, "identifier", object())
    for idx, sock in enumerate(visible):
        if sock == target or getattr(sock, "identifier", None) == tid:
            return idx / max(1, len(visible) - 1) if len(visible) > 1 else 0.0
    return 0.5


def _collect_tree_edges(tree, active_names):
    """Collect directed socket-aware edges + Geometry Nodes zone-pair ordering edges."""
    edges = []
    by_name = {n.name: n for n in tree.nodes if n.name in active_names}
    for lk in getattr(tree, "links", ()):
        fn, tn = getattr(lk, "from_node", None), getattr(lk, "to_node", None)
        if fn is None or tn is None or fn.name not in by_name or tn.name not in by_name or fn.name == tn.name:
            continue
        of = _socket_frac(getattr(fn, "outputs", ()), getattr(lk, "from_socket", None))
        inf = _socket_frac(getattr(tn, "inputs", ()), getattr(lk, "to_socket", None))
        edges.append((fn.name, tn.name, of, inf))
    for n in by_name.values():
        paired = getattr(n, "paired_output", None)
        if paired is not None and paired.name in by_name and paired.name != n.name:
            edges.append((n.name, paired.name, 0.5, 0.5))
    return edges


def _detect_primary_sources(target_nodes, edges):
    """Identify primary graph input anchors that should stay pinned at layer 0."""
    out_targets, in_deg = defaultdict(set), defaultdict(int)
    for u, v, _of, _inf in edges:
        out_targets[u].add(v)
        in_deg[v] += 1
    sources = set()
    for n in target_nodes:
        bid = str(getattr(n, "bl_idname", "") or "")
        if bid in SOURCE_NODE_TYPES and in_deg[n.name] == 0:
            sources.add(n.name)
        elif bid in MULTI_CONSUMER_SOURCE_TYPES and in_deg[n.name] == 0 and len(out_targets[n.name]) >= 2:
            sources.add(n.name)
    return sources


def _collect_zone_groups(target_nodes, edges):
    """Detect Geometry Nodes zones (Repeat/Simulation/Foreach/Closure) and their interior subgraphs."""
    by_name = {n.name: n for n in target_nodes}
    pairs = [
        (n.name, paired.name) for n in target_nodes
        if (paired := getattr(n, "paired_output", None)) is not None
        and paired.name in by_name and paired.name != n.name
        and getattr(n, "parent", None) == getattr(paired, "parent", None)
    ]
    if not pairs:
        return []
    succs, preds = defaultdict(set), defaultdict(set)
    for u, v, _of, _inf in edges:
        succs[u].add(v)
        preds[v].add(u)

    def _reach(start, adj):
        vis, q = {start}, deque([start])
        while q:
            for nb in adj[q.popleft()]:
                if nb not in vis:
                    vis.add(nb)
                    q.append(nb)
        return vis

    zones, claimed = [], set()
    for zin, zout in pairs:
        if zin in claimed or zout in claimed:
            continue
        parent = getattr(by_name[zin], "parent", None)
        interior = (_reach(zin, succs) & _reach(zout, preds)) | {zin, zout}
        members = {m for m in interior if m not in claimed and getattr(by_name[m], "parent", None) == parent}
        if zin in members and zout in members:
            zones.append((zin, zout, members))
            claimed.update(members)
    return zones


def _layout_zone_block(zin, zout, members, all_edges, sizes, *, x_gap, y_gap):
    """Lay out one Geometry Nodes zone subgraph as a padded super-node."""
    sub_ids = [zin] + sorted(m for m in members if m not in (zin, zout)) + [zout]
    sub_edges = [(u, v, of, inf) for u, v, of, inf in all_edges if u in members and v in members]
    sub_sizes = {m: sizes[m] for m in sub_ids}
    plan = compute_dag_layout(
        sub_ids, sub_edges, node_sizes=sub_sizes, source_ids={zin}, sink_ids={zout},
        x_gap=x_gap, y_gap=y_gap, component_gap=y_gap, pull_inputs_right=True,
    )
    xmin = min(plan["positions"][m][0] for m in sub_ids)
    ymax = max(plan["positions"][m][1] for m in sub_ids)
    xmax = max(plan["positions"][m][0] + sub_sizes[m][0] for m in sub_ids)
    ymin = min(plan["positions"][m][1] - sub_sizes[m][1] for m in sub_ids)
    pad = _ZONE_PADDING
    locals_map = {m: (pad + (plan["positions"][m][0] - xmin), -pad + (plan["positions"][m][1] - ymax)) for m in sub_ids}
    return locals_map, (round((xmax - xmin) + 2.0 * pad, 1), round((ymax - ymin) + 2.0 * pad, 1))


def _layout_frame_subtree(frame, frame_children, all_edges, sizes, sources, sinks, *, x_gap, y_gap):
    """Recursively lay out children inside ``frame``; returns ``(local_nodes, local_frames, (w, h))``."""
    pad_x, pad_top, pad_bot = frame_padding(frame)
    children = frame_children[frame.name]
    if not children:
        return {}, {}, estimate_node_size(frame)

    sub_ids, sub_sizes, nested_nodes, nested_frames, member_to_child = [], {}, {}, {}, {}
    for ch in children:
        sub_ids.append(ch.name)
        if ch.bl_idname == "NodeFrame":
            ln, lf, fsize = _layout_frame_subtree(ch, frame_children, all_edges, sizes, sources, sinks, x_gap=x_gap, y_gap=y_gap)
            nested_nodes[ch.name], nested_frames[ch.name], sub_sizes[ch.name] = ln, (lf, fsize), fsize
            for desc_name in ln:
                member_to_child[desc_name] = ch.name
        else:
            sub_sizes[ch.name] = sizes[ch.name]
            member_to_child[ch.name] = ch.name

    sub_edges = [
        (member_to_child[u], member_to_child[v], of, inf) for u, v, of, inf in all_edges
        if u in member_to_child and v in member_to_child and member_to_child[u] != member_to_child[v]
    ]
    plan = compute_dag_layout(
        sub_ids, sub_edges, node_sizes=sub_sizes,
        source_ids={member_to_child[s] for s in sources if s in member_to_child},
        sink_ids={member_to_child[s] for s in sinks if s in member_to_child},
        x_gap=x_gap, y_gap=y_gap, component_gap=y_gap * 1.5,
    )
    xmin = min(plan["positions"][cid][0] for cid in sub_ids)
    ymax = max(plan["positions"][cid][1] for cid in sub_ids)
    xmax = max(plan["positions"][cid][0] + sub_sizes[cid][0] for cid in sub_ids)
    ymin = min(plan["positions"][cid][1] - sub_sizes[cid][1] for cid in sub_ids)

    local_nodes, local_frames = {}, {}
    for cid in sub_ids:
        cx, cy = plan["positions"][cid]
        ox, oy = pad_x + (cx - xmin), -pad_top + (cy - ymax)
        if cid in nested_frames:
            child_frames, fsize = nested_frames[cid]
            local_frames[cid] = (ox, oy, fsize[0], fsize[1])
            for df, (fx, fy, fw, fh) in child_frames.items():
                local_frames[df] = (ox + fx, oy + fy, fw, fh)
            for desc, (dx, dy) in nested_nodes[cid].items():
                local_nodes[desc] = (ox + dx, oy + dy)
        else:
            local_nodes[cid] = (ox, oy)
    return local_nodes, local_frames, (round((xmax - xmin) + 2.0 * pad_x, 1), round((ymax - ymin) + pad_top + pad_bot, 1))


def _arrange_hierarchical(target_nodes, frames, edges, sizes, sources, sinks, *, x_gap, y_gap, component_gap, pull_inputs_right):
    """Lay out trees with ``NodeFrame``s and/or Geometry Nodes zone super-nodes cleanly."""
    frame_children, top_items = defaultdict(list), []
    for n in list(target_nodes) + list(frames):
        p = getattr(n, "parent", None)
        if p is not None and p.bl_idname == "NodeFrame":
            frame_children[p.name].append(n)
        else:
            top_items.append(n)

    top_real = [n for n in top_items if n.bl_idname != "NodeFrame"]
    zone_member_to_id, zone_locals, zone_sizes = {}, {}, {}
    for zi, (zin, zout, members) in enumerate(_collect_zone_groups(top_real, edges)):
        zid = f"__zone_{zi}_{zin}"
        zloc, zsize = _layout_zone_block(zin, zout, members, edges, sizes, x_gap=x_gap, y_gap=y_gap)
        zone_locals[zid], zone_sizes[zid] = zloc, zsize
        for m in members:
            zone_member_to_id[m] = zid

    top_ids, top_sizes, frame_nodes_map, frame_boxes_map, member_to_top, seen_zones = [], {}, {}, {}, {}, set()
    for n in top_items:
        if n.bl_idname == "NodeFrame":
            ln, lf, fsize = _layout_frame_subtree(n, frame_children, edges, sizes, sources, sinks, x_gap=x_gap, y_gap=y_gap)
            frame_nodes_map[n.name], frame_boxes_map[n.name] = ln, (lf, fsize)
            top_ids.append(n.name)
            top_sizes[n.name] = fsize
            for desc in ln:
                member_to_top[desc] = n.name
        elif n.name in zone_member_to_id:
            zid = zone_member_to_id[n.name]
            if zid not in seen_zones:
                seen_zones.add(zid)
                top_ids.append(zid)
                top_sizes[zid] = zone_sizes[zid]
                for m in zone_locals[zid]:
                    member_to_top[m] = zid
        else:
            top_ids.append(n.name)
            top_sizes[n.name] = sizes[n.name]
            member_to_top[n.name] = n.name

    top_edges = [
        (member_to_top[u], member_to_top[v], of, inf) for u, v, of, inf in edges
        if u in member_to_top and v in member_to_top and member_to_top[u] != member_to_top[v]
    ]
    plan = compute_dag_layout(
        top_ids, top_edges, node_sizes=top_sizes,
        source_ids={member_to_top[s] for s in sources if s in member_to_top},
        sink_ids={member_to_top[s] for s in sinks if s in member_to_top},
        x_gap=x_gap, y_gap=y_gap, component_gap=component_gap, pull_inputs_right=pull_inputs_right,
    )
    final_boxes, final_frames = {}, {}
    for tid in top_ids:
        tx, ty = plan["positions"][tid]
        if tid in frame_boxes_map:
            child_frames, fsize = frame_boxes_map[tid]
            final_frames[tid] = (round(tx, 1), round(ty, 1), fsize[0], fsize[1])
            for df, (fx, fy, fw, fh) in child_frames.items():
                final_frames[df] = (round(tx + fx, 1), round(ty + fy, 1), fw, fh)
            for desc, (dx, dy) in frame_nodes_map[tid].items():
                final_boxes[desc] = (round(tx + dx, 1), round(ty + dy, 1))
        elif tid in zone_locals:
            for m, (dx, dy) in zone_locals[tid].items():
                final_boxes[m] = (round(tx + dx, 1), round(ty + dy, 1))
        else:
            final_boxes[tid] = (round(tx, 1), round(ty, 1))
    return plan, final_boxes, final_frames


def _update_frame_geometry(frame, fx, fy, fw, fh):
    """Update a ``NodeFrame``'s position and bounds cleanly (fixes ``shrink=False`` banners & empty frames)."""
    moved = set_node_location_abs(frame, (fx, fy))
    try:
        if abs(float(getattr(frame, "width", 0.0)) - fw) > 0.5:
            frame.width, moved = float(fw), True
        if abs(float(getattr(frame, "height", 0.0)) - fh) > 0.5:
            frame.height, moved = float(fh), True
    except (AttributeError, TypeError, RuntimeError):
        pass
    return moved


def arrange_node_tree(
    tree, *, selected_only=False, x_gap=DEFAULT_X_GAP, y_gap=DEFAULT_Y_GAP,
    component_gap=DEFAULT_COMPONENT_GAP, ui_scale=None, preserve_frames=True,
    pull_inputs_right=True, preserve_center=True,
):
    """Distribute ``tree`` left-to-right with zero overlap while preserving artist ``NodeFrame``s & viewport."""
    empty = {
        "nodes_laid_out": 0, "nodes_moved": 0, "layers": 0,
        "overlaps_before": 0, "overlaps_after": 0, "backward_links": 0,
        "frames_preserved": bool(preserve_frames), "positions": {},
    }
    if not is_layoutable_tree(tree):
        return empty
    scale = current_ui_scale() if ui_scale is None else float(ui_scale)
    all_real = [n for n in tree.nodes if n.bl_idname != "NodeFrame"]
    target_nodes = [n for n in all_real if getattr(n, "select", False)] if selected_only else all_real
    if (selected_only and len(target_nodes) < 2) or not target_nodes:
        return empty

    all_frames = [n for n in tree.nodes if n.bl_idname == "NodeFrame"]
    overlaps_before = len(find_overlaps(tree, ui_scale=scale, include_frames=bool(all_frames and not selected_only)))
    by_name = {n.name: n for n in target_nodes}
    sizes = {n.name: estimate_node_size(n, ui_scale=scale) for n in target_nodes}
    edges = _collect_tree_edges(tree, set(by_name))
    sources = _detect_primary_sources(target_nodes, edges)
    sinks = {n.name for n in target_nodes if n.bl_idname in SINK_NODE_TYPES}

    anchor_center = None
    if selected_only or preserve_center:
        rects = [node_rect(n, ui_scale=scale) for n in target_nodes]
        cx = 0.5 * (min(r[0] for r in rects) + max(r[2] for r in rects))
        cy = 0.5 * (min(r[1] for r in rects) + max(r[3] for r in rects))
        all_near_origin = (
            not selected_only
            and all(abs(node_location_abs(n)[0]) < 80.0 and abs(node_location_abs(n)[1]) < 80.0 for n in target_nodes)
        )
        anchor_center = (0.0, 0.0) if all_near_origin else (cx, cy)

    frames = all_frames if (preserve_frames and not selected_only) else []
    has_zones = any(getattr(n, "paired_output", None) is not None for n in target_nodes)
    if frames or has_zones:
        plan, final_boxes, final_frames = _arrange_hierarchical(
            target_nodes, frames, edges, sizes, sources, sinks,
            x_gap=x_gap, y_gap=y_gap, component_gap=component_gap, pull_inputs_right=pull_inputs_right,
        )
    else:
        plan = compute_dag_layout(
            [n.name for n in target_nodes], edges, node_sizes=sizes, source_ids=sources, sink_ids=sinks,
            x_gap=x_gap, y_gap=y_gap, component_gap=component_gap, pull_inputs_right=pull_inputs_right,
        )
        final_boxes, final_frames = plan["positions"], {}

    if anchor_center is not None and final_boxes:
        xs0 = [final_boxes[n.name][0] for n in target_nodes if n.name in final_boxes]
        xs1 = [final_boxes[n.name][0] + sizes[n.name][0] for n in target_nodes if n.name in final_boxes]
        ys0 = [final_boxes[n.name][1] - sizes[n.name][1] for n in target_nodes if n.name in final_boxes]
        ys1 = [final_boxes[n.name][1] for n in target_nodes if n.name in final_boxes]
        dx = float(round(anchor_center[0] - 0.5 * (min(xs0) + max(xs1))))
        dy = float(round(anchor_center[1] - 0.5 * (min(ys0) + max(ys1))))
        final_boxes = {k: (round(v[0] + dx, 1), round(v[1] + dy, 1)) for k, v in final_boxes.items()}
        final_frames = {k: (round(v[0] + dx, 1), round(v[1] + dy, 1), v[2], v[3]) for k, v in final_frames.items()}

    if selected_only and final_boxes:
        target_set = set(by_name)
        fixed_rects = [node_rect(n, ui_scale=scale) for n in all_real if n.name not in target_set]
        sdx, sdy = find_collision_free_shift(final_boxes, sizes, fixed_rects, x_gap=x_gap, y_gap=y_gap)
        if sdx or sdy:
            final_boxes = {k: (round(v[0] + sdx, 1), round(v[1] + sdy, 1)) for k, v in final_boxes.items()}

    nodes_moved = 0
    if final_frames:
        frame_by_name = {f.name: f for f in frames}
        def _depth(fr):
            d, cur = 0, getattr(fr, "parent", None)
            while cur is not None and d < 16:
                d, cur = d + 1, getattr(cur, "parent", None)
            return d
        for fname in sorted(final_frames, key=lambda fn: _depth(frame_by_name[fn])):
            _update_frame_geometry(frame_by_name[fname], *final_frames[fname])

    final_locations = {}
    for n in target_nodes:
        if n.name in final_boxes:
            loc_xy = box_top_left_to_location(n, *final_boxes[n.name], ui_scale=scale)
            final_locations[n.name] = loc_xy
            if set_node_location_abs(n, loc_xy):
                nodes_moved += 1

    target_set = set(by_name)
    all_overlaps = find_overlaps(tree, ui_scale=scale, include_frames=bool(frames))
    overlaps_after = sum(1 for a, b in all_overlaps if a in target_set or b in target_set) if selected_only else len(all_overlaps)
    backward_links = sum(
        1 for u, v, _of, _inf in edges
        if u in final_locations and v in final_locations and final_locations[u][0] >= final_locations[v][0]
    )
    return {
        "nodes_laid_out": len(target_nodes), "nodes_moved": nodes_moved, "layers": len(plan["columns"]),
        "overlaps_before": overlaps_before, "overlaps_after": overlaps_after, "backward_links": backward_links,
        "frames_preserved": bool(preserve_frames), "positions": final_locations,
        "layers_map": plan["layers"], "columns": plan["columns"], "long_edges": plan["long_edges"],
    }


def place_new_nodes_locally(tree, new_node_names, *, x_gap=DEFAULT_X_GAP, y_gap=DEFAULT_Y_GAP, ui_scale=None):
    """Place ``new_node_names`` as rigid L->R connected sub-blocks relative to fixed neighbors with zero overlap."""
    if not is_layoutable_tree(tree) or not new_node_names:
        return 0
    scale = current_ui_scale() if ui_scale is None else float(ui_scale)
    new_set = set(new_node_names)
    new_nodes = [n for n in tree.nodes if n.bl_idname != "NodeFrame" and n.name in new_set]
    if not new_nodes:
        return 0

    fixed_nodes = [n for n in tree.nodes if n.bl_idname != "NodeFrame" and n.name not in new_set]
    occupied = [node_rect(n, ui_scale=scale) for n in fixed_nodes]
    fixed_by_name, new_by_name = {n.name: n for n in fixed_nodes}, {n.name: n for n in new_nodes}
    sizes = {n.name: estimate_node_size(n, ui_scale=scale) for n in new_nodes}

    internal_edges = _collect_tree_edges(tree, set(new_by_name))
    adj, ext_preds, ext_succs = defaultdict(set), defaultdict(list), defaultdict(list)
    for u, v, _of, _inf in internal_edges:
        adj[u].add(v)
        adj[v].add(u)
    for lk in getattr(tree, "links", ()):
        fn, tn = getattr(lk, "from_node", None), getattr(lk, "to_node", None)
        if fn is None or tn is None:
            continue
        if tn.name in new_by_name and fn.name in fixed_by_name:
            ext_preds[tn.name].append(fn)
        elif fn.name in new_by_name and tn.name in fixed_by_name:
            ext_succs[fn.name].append(tn)

    seen, components = set(), []
    for n in new_nodes:
        if n.name in seen:
            continue
        comp, stack = [], [n.name]
        seen.add(n.name)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb in adj[cur]:
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        components.append(comp)

    placed_count = 0
    for comp in components:
        cset = set(comp)
        cedges = [e for e in internal_edges if e[0] in cset and e[1] in cset]
        csizes = {m: sizes[m] for m in comp}
        plan = compute_dag_layout(
            comp, cedges, node_sizes=csizes,
            source_ids=_detect_primary_sources([new_by_name[m] for m in comp], cedges),
            sink_ids={m for m in comp if new_by_name[m].bl_idname in SINK_NODE_TYPES},
            x_gap=x_gap, y_gap=y_gap,
        )
        raw_boxes = plan["positions"]
        bx0 = min(raw_boxes[m][0] for m in comp)
        bx1 = max(raw_boxes[m][0] + csizes[m][0] for m in comp)
        by0 = min(raw_boxes[m][1] - csizes[m][1] for m in comp)
        by1 = max(raw_boxes[m][1] for m in comp)
        bw, bh = bx1 - bx0, by1 - by0

        b_preds = [p for m in comp for p in ext_preds[m]]
        b_succs = [s for m in comp for s in ext_succs[m]]
        if b_preds and b_succs:
            px = max(node_rect(p, ui_scale=scale)[2] for p in b_preds)
            sx = min(node_rect(s, ui_scale=scale)[0] for s in b_succs)
            target_x0 = 0.5 * (px + sx - bw) if sx > px else (sx - bw - x_gap)
            target_cy = sum(0.5 * (node_rect(n, ui_scale=scale)[1] + node_rect(n, ui_scale=scale)[3]) for n in b_preds + b_succs) / len(b_preds + b_succs)
        elif b_succs:
            sx = min(node_rect(s, ui_scale=scale)[0] for s in b_succs)
            target_x0 = sx - bw - x_gap
            target_cy = sum(0.5 * (node_rect(n, ui_scale=scale)[1] + node_rect(n, ui_scale=scale)[3]) for n in b_succs) / len(b_succs)
        elif b_preds:
            px = max(node_rect(p, ui_scale=scale)[2] for p in b_preds)
            target_x0 = px + x_gap
            target_cy = sum(0.5 * (node_rect(n, ui_scale=scale)[1] + node_rect(n, ui_scale=scale)[3]) for n in b_preds) / len(b_preds)
        elif occupied:
            target_x0, target_cy = min(r[0] for r in occupied) - bw - x_gap, max(r[3] for r in occupied) - 0.5 * bh
        else:
            target_x0, target_cy = 0.0, 0.0

        dx0, dy0 = target_x0 - bx0, target_cy - 0.5 * (by0 + by1)
        anchored = {m: (raw_boxes[m][0] + dx0, raw_boxes[m][1] + dy0) for m in comp}
        sdx, sdy = find_collision_free_shift(anchored, csizes, occupied, x_gap=x_gap, y_gap=y_gap, margin=12.0)
        for m in comp:
            fx, fy = anchored[m][0] + sdx, anchored[m][1] + sdy
            loc_xy = box_top_left_to_location(new_by_name[m], fx, fy, ui_scale=scale)
            set_node_location_abs(new_by_name[m], loc_xy)
            occupied.append((fx, fy - csizes[m][1], fx + csizes[m][0], fy))
            placed_count += 1
    return placed_count
