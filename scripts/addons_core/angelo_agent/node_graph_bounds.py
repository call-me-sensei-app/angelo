# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3.1 anchor-aware node bounds, allowlist checks, and O(N log N) overlap detection (NO_NUMPY_OK).

Calibrated against ``source/blender/editors/space_node/node_draw.cc``:
- Allowlists native editable Blender node trees (rejects ``ANGELO_GenerationFlowTree``,
  unknown custom trees, linked libraries, and read-only library overrides).
- Models exact logical anchor offsets for expanded nodes, collapsed nodes (``node.hide``),
  ``NodeReroute``, ``show_preview`` top clearance, and ``NodeFrame`` label/shrink margins.
- Uses an ``O(N log N + K)`` sweep-line overlap detector with early-exit and bounded storage.
"""

LAYOUTABLE_TREE_TYPES = frozenset({
    "ShaderNodeTree",
    "GeometryNodeTree",
    "CompositorNodeTree",
    "TextureNodeTree",
})
EXCLUDED_TREE_TYPES = frozenset({"ANGELO_GenerationFlowTree", "AngeloFlowNodeTree"})

SOURCE_NODE_TYPES = frozenset({"NodeGroupInput", "CompositorNodeRLayers"})
MULTI_CONSUMER_SOURCE_TYPES = frozenset({"ShaderNodeTexCoord", "TextureNodeCoordinates"})
SINK_NODE_TYPES = frozenset({
    "ShaderNodeOutputMaterial", "ShaderNodeOutputWorld", "ShaderNodeOutputLight",
    "ShaderNodeOutputAOV", "ShaderNodeOutputLineStyle",
    "CompositorNodeComposite", "CompositorNodeViewer", "CompositorNodeOutputFile",
    "GeometryNodeViewer", "TextureNodeOutput", "NodeGroupOutput",
})

_WIDE_NODE_TYPES = frozenset({
    "ShaderNodeBsdfPrincipled", "ShaderNodeTexImage", "ShaderNodeTexEnvironment",
    "ShaderNodeValToRGB", "ShaderNodeRGBCurve", "ShaderNodeVectorCurve", "ShaderNodeFloatCurve",
    "CompositorNodeValToRGB", "CompositorNodeCurveRGB", "CompositorNodeCurveVec",
    "CompositorNodeImage", "CompositorNodeColorBalance", "CompositorNodeRLayers",
    "CompositorNodeCryptomatteV2", "ShaderNodeTexAngeloSolid", "ShaderNodeTexAngeloEarth",
    "ShaderNodeTexAngeloSnow", "ShaderNodeTexAngeloCloth",
})

_EXTRA_NODE_HEIGHT = {
    "ShaderNodeValToRGB": 96.0, "CompositorNodeValToRGB": 96.0, "TextureNodeValToRGB": 96.0,
    "ShaderNodeRGBCurve": 210.0, "ShaderNodeVectorCurve": 210.0, "ShaderNodeFloatCurve": 210.0,
    "CompositorNodeCurveRGB": 210.0, "CompositorNodeCurveVec": 210.0,
    "ShaderNodeTexImage": 150.0, "ShaderNodeTexEnvironment": 150.0, "CompositorNodeImage": 150.0,
    "ShaderNodeTexSky": 140.0, "ShaderNodeTexCoord": 56.0, "ShaderNodeAttribute": 52.0,
    "ShaderNodeUVMap": 44.0, "ShaderNodeAmbientOcclusion": 44.0,
    "ShaderNodeMix": 52.0, "ShaderNodeMixRGB": 52.0, "ShaderNodeMath": 48.0, "ShaderNodeVectorMath": 48.0,
    "FunctionNodeIntegerMath": 48.0, "FunctionNodeBooleanMath": 48.0, "FunctionNodeCompare": 52.0,
    "ShaderNodeMapRange": 44.0, "ShaderNodeTexNoise": 52.0, "ShaderNodeTexVoronoi": 52.0,
    "ShaderNodeTexWave": 52.0, "ShaderNodeTexBrick": 44.0, "ShaderNodeTexGradient": 32.0,
    "ShaderNodeTexGabor": 44.0, "ShaderNodeTexAngeloSolid": 110.0, "ShaderNodeTexAngeloEarth": 110.0,
    "ShaderNodeTexAngeloSnow": 110.0, "ShaderNodeTexAngeloCloth": 110.0,
    "ShaderNodeBump": 32.0, "ShaderNodeNormalMap": 32.0, "ShaderNodeDisplacement": 32.0,
    "ShaderNodeVectorDisplacement": 32.0, "ShaderNodeMapping": 34.0,
    "ShaderNodeGroup": 26.0, "GeometryNodeGroup": 26.0, "CompositorNodeGroup": 26.0,
    "GeometryNodeBake": 76.0, "GeometryNodeStringToCurves": 120.0,
    "CompositorNodeRLayers": 92.0, "CompositorNodeCryptomatteV2": 140.0,
    "CompositorNodeGlare": 96.0, "CompositorNodeBlur": 68.0, "CompositorNodeColorBalance": 170.0,
}

_LOC_LIMIT = 900000.0
_FRAME_MARGIN = 30.0
_ZONE_PADDING = 30.0
_MAX_REPORTED_OVERLAPS = 512


def is_layoutable_tree(tree):
    """True when ``tree`` is a local editable native Blender NodeTree (allowlisted)."""
    if tree is None or getattr(tree, "nodes", None) is None:
        return False
    if getattr(tree, "library", None) is not None:
        return False
    if getattr(tree, "override_library", None) is not None and not getattr(tree, "is_editable", True):
        return False
    if getattr(tree, "is_embedded_data", False) is False and getattr(tree, "is_editable", True) is False:
        return False
    bid = str(getattr(tree, "bl_idname", "") or "")
    return bid in LAYOUTABLE_TREE_TYPES and bid not in EXCLUDED_TREE_TYPES


def current_ui_scale(bpy_mod=None):
    """Best-effort Blender effective UI scale factor (1.0 in background/headless/tests)."""
    try:
        if bpy_mod is None:
            import bpy as bpy_mod
        scale = float(bpy_mod.context.preferences.system.ui_scale)
        return scale if scale > 0.25 else 1.0
    except Exception:  # noqa: BLE001
        return 1.0


def node_location_abs(node):
    """Return ``(x, y)`` logical coordinates of ``node`` in tree space."""
    loc = getattr(node, "location_absolute", None)
    if loc is not None:
        return (float(loc[0]), float(loc[1]))
    raw = getattr(node, "location", (0.0, 0.0))
    x, y = float(raw[0]), float(raw[1])
    parent = getattr(node, "parent", None)
    seen = set()
    while parent is not None and id(parent) not in seen:
        seen.add(id(parent))
        pl = getattr(parent, "location", (0.0, 0.0))
        x += float(pl[0])
        y += float(pl[1])
        parent = getattr(parent, "parent", None)
    return (x, y)


def _clamp_xy(pos):
    x = max(-_LOC_LIMIT, min(_LOC_LIMIT, float(pos[0])))
    y = max(-_LOC_LIMIT, min(_LOC_LIMIT, float(pos[1])))
    return (round(x, 1), round(y, 1))


def set_node_location_abs(node, pos):
    """Write ``(x, y)`` tree-space coordinates safely (frame-parent aware, skips no-op writes)."""
    xy = _clamp_xy(pos)
    cur = node_location_abs(node)
    if abs(cur[0] - xy[0]) < 0.25 and abs(cur[1] - xy[1]) < 0.25:
        return False
    parent = getattr(node, "parent", None)
    if parent is not None:
        if hasattr(node, "location_absolute"):
            try:
                node.location_absolute = xy
                return True
            except (AttributeError, TypeError, RuntimeError):
                pass
        px, py = node_location_abs(parent)
        node.location = _clamp_xy((xy[0] - px, xy[1] - py))
        return True
    if getattr(node, "bl_idname", "") == "NodeFrame" and hasattr(node, "location_absolute"):
        try:
            node.location_absolute = xy
            return True
        except (AttributeError, TypeError, RuntimeError):
            pass
    node.location = xy
    return True


def frame_padding(frame):
    """Return ``(pad_x, pad_top, pad_bottom)`` matching ``node_draw.cc:3514-3538``."""
    label = str(getattr(frame, "label", "") or "").strip()
    label_size = float(getattr(frame, "label_size", 20.0) or 20.0)
    pad_top = max(_FRAME_MARGIN, 1.5 * label_size + 10.0) if label else _FRAME_MARGIN
    return (_FRAME_MARGIN, round(pad_top, 1), _FRAME_MARGIN)


def _estimate_expanded_height(node, bid):
    outs = [s for s in getattr(node, "outputs", ()) if getattr(s, "enabled", True) and not getattr(s, "hide", False)]
    ins = [s for s in getattr(node, "inputs", ()) if getattr(s, "enabled", True) and not getattr(s, "hide", False)]
    panels = list(getattr(node, "panel_states", ()) or ())
    closed_panels = sum(1 for p in panels if getattr(p, "is_collapsed", True))
    open_panels = len(panels) - closed_panels

    out_h = len(outs) * 22.0
    in_h = 0.0
    if closed_panels > 0 and bid == "ShaderNodeBsdfPrincipled":
        in_h = 8 * 22.0 + closed_panels * 24.0 + open_panels * 96.0
    elif closed_panels > 0:
        visible_est = min(len(ins), max(6, len(ins) - closed_panels * 3))
        in_h = visible_est * 22.0 + closed_panels * 24.0 + open_panels * 48.0
        for s in ins[:visible_est]:
            if (not getattr(s, "is_linked", False) and getattr(s, "type", "") in {"VECTOR", "ROTATION"}
                    and not getattr(s, "hide_value", False)):
                in_h += 64.0
    else:
        for s in ins:
            if (not getattr(s, "is_linked", False) and getattr(s, "type", "") in {"VECTOR", "ROTATION"}
                    and not getattr(s, "hide_value", False)):
                in_h += 86.0
            else:
                in_h += 22.0

    extra_h = _EXTRA_NODE_HEIGHT.get(bid, 0.0)
    return max(68.0, 34.0 + out_h + in_h + extra_h + 24.0)


def node_bounds_offsets(node, *, ui_scale=1.0):
    """Return logical ``(dx_min, dy_min, dx_max, dy_max)`` relative to ``node_location_abs(node)``."""
    bid = str(getattr(node, "bl_idname", "") or "")
    if bid == "NodeReroute":
        has_label = bool(str(getattr(node, "label", "") or "").strip())
        return (-14.0, -14.0, 14.0, 32.0 if has_label else 14.0)

    scale = max(0.5, float(ui_scale or 1.0))
    dims = getattr(node, "dimensions", None)
    dim_w = float(dims[0]) / scale if (dims is not None and len(dims) >= 2 and float(dims[0]) > 1.0) else 0.0
    dim_h = float(dims[1]) / scale if (dims is not None and len(dims) >= 2 and float(dims[1]) > 1.0) else 0.0

    if bid == "NodeFrame":
        raw_w = float(getattr(node, "width", 0.0) or 0.0)
        raw_h = float(getattr(node, "height", 0.0) or 0.0)
        w = max(raw_w, dim_w, 150.0)
        h = max(raw_h, dim_h, 100.0)
        return (0.0, -round(h, 1), round(w, 1), 0.0)

    raw_w = float(getattr(node, "width", 0.0) or 0.0)
    fallback_w = 240.0 if bid in _WIDE_NODE_TYPES else 140.0
    width = max(raw_w if raw_w > 1.0 else fallback_w, dim_w, 120.0)

    if getattr(node, "hide", False):
        # node_draw.cc:1344-1352: collapsed nodes center vertically around loc.y - 10.
        vis_in = sum(1 for s in getattr(node, "inputs", ()) if getattr(s, "enabled", True) and not getattr(s, "hide", False))
        vis_out = sum(1 for s in getattr(node, "outputs", ()) if getattr(s, "enabled", True) and not getattr(s, "hide", False))
        est_h = max(36.0, 10.0 * max(vis_in, vis_out, 2) + 8.0)
        h = max(dim_h, est_h)
        half_h = 0.5 * h
        return (0.0, round(-10.0 - half_h, 1), round(width, 1), round(-10.0 + half_h, 1))

    est_h = _estimate_expanded_height(node, bid)
    body_h = max(dim_h + 6.0, est_h * 0.85) if dim_h > 20.0 else est_h
    preview_top = min(width, 130.0) if getattr(node, "show_preview", False) else 0.0
    return (0.0, -round(body_h, 1), round(width, 1), round(preview_top, 1))


def estimate_node_size(node, *, ui_scale=1.0):
    """Return total logical ``(width, height)`` bounding size of ``node``."""
    dx0, dy0, dx1, dy1 = node_bounds_offsets(node, ui_scale=ui_scale)
    return (round(dx1 - dx0, 1), round(dy1 - dy0, 1))


def node_rect(node, *, ui_scale=1.0):
    """Return ``(xmin, ymin, xmax, ymax)`` visual box of ``node`` in logical tree space."""
    x, y = node_location_abs(node)
    dx0, dy0, dx1, dy1 = node_bounds_offsets(node, ui_scale=ui_scale)
    return (x + dx0, y + dy0, x + dx1, y + dy1)


def box_top_left_to_location(node, bx, by_top, *, ui_scale=1.0):
    """Convert a DAG visual box top-left ``(bx, by_top)`` into exact Blender ``location_absolute``."""
    dx0, _dy0, _dx1, dy1 = node_bounds_offsets(node, ui_scale=ui_scale)
    return (round(float(bx) - dx0, 1), round(float(by_top) - dy1, 1))


def rects_overlap(a, b, *, margin=0.0):
    """True if two ``(xmin, ymin, xmax, ymax)`` boxes overlap within ``margin`` clearance."""
    return (a[0] < b[2] + margin and b[0] < a[2] + margin
            and a[1] < b[3] + margin and b[1] < a[3] + margin)


def find_collision_free_shift(target_boxes, sizes, fixed_rects, *, x_gap=90.0, y_gap=44.0, margin=16.0):
    """Find minimal ``(dx, dy)`` shifting ``target_boxes`` clear of all ``fixed_rects``."""
    if not fixed_rects or not target_boxes:
        return (0.0, 0.0)
    base_rects = [(bx, by - sizes[k][1], bx + sizes[k][0], by) for k, (bx, by) in target_boxes.items()]

    def _clear(dx, dy):
        for x0, y0, x1, y1 in base_rects:
            r = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
            for fr in fixed_rects:
                if rects_overlap(r, fr, margin=margin):
                    return False
        return True

    if _clear(0.0, 0.0):
        return (0.0, 0.0)
    bx0, by0 = min(r[0] for r in base_rects), min(r[1] for r in base_rects)
    bx1, by1 = max(r[2] for r in base_rects), max(r[3] for r in base_rects)
    step_y = max(y_gap + 24.0, min((by1 - by0) * 0.5, 180.0))
    step_x = max(x_gap + 24.0, min((bx1 - bx0) * 0.5, 220.0))
    for ring in range(1, 28):
        for sgn in (1, -1):
            if _clear(0.0, sgn * ring * step_y):
                return (0.0, round(sgn * ring * step_y, 1))
        for sgn in (-1, 1):
            if _clear(sgn * ring * step_x, 0.0):
                return (round(sgn * ring * step_x, 1), 0.0)
    top_fixed = max(r[3] for r in fixed_rects)
    return (0.0, round(top_fixed + y_gap + margin - by0, 1))


def _is_ancestor(maybe_anc, node):
    cur = getattr(node, "parent", None)
    seen = set()
    while cur is not None and id(cur) not in seen:
        if cur == maybe_anc:
            return True
        seen.add(id(cur))
        cur = getattr(cur, "parent", None)
    return False


def _frame_visual_rects(tree, *, ui_scale=1.0):
    """Compute effective visual rects of all ``NodeFrame``s in ``tree`` (handling ``shrink`` & nesting)."""
    frames = [n for n in tree.nodes if n.bl_idname == "NodeFrame"]
    if not frames:
        return {}
    by_parent = {}
    for n in tree.nodes:
        p = getattr(n, "parent", None)
        if p is not None and p.bl_idname == "NodeFrame":
            by_parent.setdefault(p.name, []).append(n)
    cache = {}

    def _compute(fr, stack):
        if fr.name in cache:
            return cache[fr.name]
        if fr.name in stack:
            return node_rect(fr, ui_scale=ui_scale)
        stack.add(fr.name)
        ch_rects = []
        for ch in by_parent.get(fr.name, ()):
            ch_rects.append(_compute(ch, stack) if ch.bl_idname == "NodeFrame" else node_rect(ch, ui_scale=ui_scale))
        pad_x, pad_top, pad_bot = frame_padding(fr)
        own = node_rect(fr, ui_scale=ui_scale)
        if not ch_rects:
            res = own
        else:
            r = (
                min(c[0] for c in ch_rects) - pad_x,
                min(c[1] for c in ch_rects) - pad_bot,
                max(c[2] for c in ch_rects) + pad_x,
                max(c[3] for c in ch_rects) + pad_top,
            )
            if not getattr(fr, "shrink", True):
                res = (min(r[0], own[0]), min(r[1], own[1]), max(r[2], own[2]), max(r[3], own[3]))
            else:
                res = r
        cache[fr.name] = res
        return res

    for fr in frames:
        _compute(fr, set())
    return cache


def find_overlaps(
    tree,
    *,
    margin=0.0,
    ui_scale=1.0,
    nodes=None,
    include_frames=False,
    stop_at_first=False,
    max_pairs=_MAX_REPORTED_OVERLAPS,
):
    """O(N log N + K) X-sweep overlap detector; optionally includes unrelated ``NodeFrame`` collisions."""
    if nodes is not None:
        items = list(nodes)
    else:
        items = [n for n in tree.nodes if include_frames or n.bl_idname != "NodeFrame"]
    if len(items) < 2:
        return []
    frame_rects = _frame_visual_rects(tree, ui_scale=ui_scale) if include_frames else {}
    entries = []
    for n in items:
        rect = frame_rects.get(n.name) if (include_frames and n.bl_idname == "NodeFrame") else node_rect(n, ui_scale=ui_scale)
        entries.append((rect[0], rect[1], rect[2], rect[3], n))
    entries.sort(key=lambda e: e[0])

    overlaps = []
    active = []
    m = float(margin)
    for cur in entries:
        x0, y0, x1, y1, node_b = cur
        # Drop active boxes that ended strictly left of x0 - margin
        kept = []
        for prev in active:
            if prev[2] + m > x0:
                kept.append(prev)
                if y0 < prev[3] + m and prev[1] < y1 + m:
                    node_a = prev[4]
                    if include_frames and (_is_ancestor(node_a, node_b) or _is_ancestor(node_b, node_a)):
                        continue
                    overlaps.append((node_a.name, node_b.name))
                    if stop_at_first or len(overlaps) >= max_pairs:
                        return overlaps
        kept.append(cur)
        active = kept
    return overlaps


def has_any_overlap(tree, *, margin=0.0, ui_scale=1.0, nodes=None, include_frames=False):
    """Fast early-exit boolean overlap check."""
    return bool(find_overlaps(tree, margin=margin, ui_scale=ui_scale, nodes=nodes,
                              include_frames=include_frames, stop_at_first=True))


def is_degenerate_or_overlapping(tree, *, ui_scale=1.0, margin=0.0):
    """True if ``tree`` has >= 2 non-frame nodes that overlap or share coordinates."""
    if not is_layoutable_tree(tree):
        return False
    items = [n for n in tree.nodes if n.bl_idname != "NodeFrame"]
    return len(items) >= 2 and has_any_overlap(tree, margin=margin, ui_scale=ui_scale, nodes=items)


def has_zero_stacked_linked_nodes(tree):
    """True when >= 2 linked non-frame nodes sit at exact ``(0, 0)`` (programmatic unplaced graph)."""
    if not is_layoutable_tree(tree):
        return False
    linked = set()
    for lk in getattr(tree, "links", ()):
        if lk.from_node and lk.to_node:
            linked.add(lk.from_node.name)
            linked.add(lk.to_node.name)
    if len(linked) < 2:
        return False
    zero_count = 0
    for n in tree.nodes:
        if n.bl_idname == "NodeFrame" or n.name not in linked:
            continue
        x, y = node_location_abs(n)
        if abs(x) <= 0.5 and abs(y) <= 0.5:
            zero_count += 1
            if zero_count >= 2:
                return True
    return False
