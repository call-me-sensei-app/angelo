# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Synchronous, preference-aware left-to-right auto-layout finalizer for scripts, programs & builders (NO_NUMPY_OK).

Single unified orchestration layer across GUI and Headless/MCP:
- ``finalize_generated_tree(tree)``: coordinate-only L->R finalizer for brand-new generated graphs.
- ``auto_layout_after_edit(tree, before_snapshot, ...)``: preserves clean artist graphs (moving only
  new unplaced nodes as rigid L->R sub-blocks) while fully arranging starter/rebuilt/stacked trees.
- ``ScriptPass(bpy)``: lazy O(N) snapshots (zero upfront O(N^2) overlap scan, prioritizes active/GN
  trees without starving ``node_groups``), skips opened ``.blend`` files & rollback dry-runs, rolls
  back partial coordinates on failure, and returns structured layout readback.
- ``auto_layout_stage_trees(stage, before_uids)`` & ``auto_layout_live_trees(bpy, before_uids)``:
  synchronous in-Undo-step finalizers covering all studio cards and ``angelo_scene_program`` builders
  without any out-of-Undo background timer mutation.
"""

from . import compositor_stack, node_graph_layout as layout, node_layout_setting as setting

MAX_SCRIPT_TREES = 1024
_MAX_LINK_SIG = 256
_SKIPPED = (ReferenceError, RuntimeError, AttributeError, TypeError, ValueError)


def _tree_key(tree):
    uid = getattr(tree, "session_uid", None)
    if isinstance(uid, int) and uid > 0:
        return ("uid", uid)
    as_ptr = getattr(tree, "as_pointer", None)
    if callable(as_ptr):
        try:
            return ("ptr", int(as_ptr()))
        except Exception:  # noqa: BLE001
            pass
    return ("id", id(tree))


def iter_local_node_trees(bpy_mod):
    """Yield every local editable native NodeTree, prioritizing node_groups & active scene/in-use trees."""
    data = getattr(bpy_mod, "data", None)
    if data is None:
        return
    seen = set()

    def _emit(tree):
        if not layout.is_layoutable_tree(tree):
            return None
        key = _tree_key(tree)
        if key in seen:
            return None
        seen.add(key)
        return tree

    # 1. Node groups (Geometry/Shader/Compositor groups) & Scene compositors first — never starved by large material libs.
    for ng in getattr(data, "node_groups", None) or ():
        tree = _emit(ng)
        if tree is not None:
            yield tree

    for scene in getattr(data, "scenes", None) or ():
        if getattr(scene, "library", None) is not None:
            continue
        for ctree in compositor_stack.groups(scene):
            tree = _emit(ctree)
            if tree is not None:
                yield tree
        legacy = getattr(scene, "node_tree", None)
        tree = _emit(legacy)
        if tree is not None:
            yield tree

    # 2. In-use datablocks before 0-user orphans across worlds, lights, materials, textures, linestyles.
    orphans = []
    for coll_name in ("worlds", "lights", "materials", "textures", "linestyles"):
        for block in getattr(data, coll_name, None) or ():
            if getattr(block, "library", None) is not None:
                continue
            nt = getattr(block, "node_tree", None)
            if nt is None:
                continue
            if int(getattr(block, "users", 1) or 0) > 0:
                tree = _emit(nt)
                if tree is not None:
                    yield tree
            else:
                orphans.append(nt)
    for nt in orphans:
        tree = _emit(nt)
        if tree is not None:
            yield tree


def _node_uid(node):
    ident = getattr(node, "angelo_identifier", None)
    if ident is not None and ident != 0:
        return ("aid", int(ident))
    as_ptr = getattr(node, "as_pointer", None)
    if callable(as_ptr):
        try:
            return ("ptr", int(as_ptr()))
        except Exception:  # noqa: BLE001
            pass
    return ("id", id(node))


def _link_signature(tree):
    links = getattr(tree, "links", None)
    if links is None:
        return (0, ())
    count = len(links)
    if count > _MAX_LINK_SIG:
        return (count, None)
    sig = []
    for lk in links:
        fn, tn = getattr(lk, "from_node", None), getattr(lk, "to_node", None)
        if fn is None or tn is None:
            continue
        fs = getattr(getattr(lk, "from_socket", None), "identifier", "")
        ts = getattr(getattr(lk, "to_socket", None), "identifier", "")
        sig.append((fn.name, fs, tn.name, ts))
    sig.sort()
    return (count, tuple(sig))


def snapshot_tree(tree, *, ui_scale=None, compute_overlaps=False):
    """Capture a lightweight O(N) snapshot of ``tree`` (computes overlaps lazily unless requested)."""
    scale = layout.current_ui_scale() if ui_scale is None else float(ui_scale)
    if not layout.is_layoutable_tree(tree):
        return {"pos": {}, "uids": {}, "links": (0, ()), "ui_scale": scale, "had_overlaps": False}
    nodes = [n for n in tree.nodes if n.bl_idname != "NodeFrame"]
    pos = {n.name: layout.node_location_abs(n) for n in nodes}
    uids = {n.name: _node_uid(n) for n in nodes}
    overlaps = layout.has_any_overlap(tree, ui_scale=scale, nodes=nodes) if compute_overlaps else None
    return {"pos": pos, "uids": uids, "links": _link_signature(tree), "ui_scale": scale, "had_overlaps": overlaps}


def _unpack_snapshot(snap, default_scale):
    if isinstance(snap, dict):
        return snap["pos"], snap.get("uids") or {}, snap["links"], float(snap.get("ui_scale", default_scale)), snap.get("had_overlaps")
    # Backward compatibility for legacy 3-tuple snapshots (pos, had_overlaps, link_count)
    pos, had_overlaps, link_count = snap
    return pos, {}, (int(link_count), None), default_scale, bool(had_overlaps)


def _node_is_zero_origin(node):
    x, y = layout.node_location_abs(node)
    return abs(x) <= 0.5 and abs(y) <= 0.5


def _has_backward_flow(tree):
    """True when a strict majority of linked edges flow genuinely right-to-left (source.x > target.x + 10)."""
    links = [lk for lk in getattr(tree, "links", ()) if lk.from_node and lk.to_node
             and lk.from_node.bl_idname != "NodeFrame" and lk.to_node.bl_idname != "NodeFrame"
             and lk.from_node != lk.to_node]
    if not links:
        return False
    backward = sum(1 for lk in links if layout.node_location_abs(lk.from_node)[0] > layout.node_location_abs(lk.to_node)[0] + 10.0)
    return backward * 2 > len(links)


def compact_layout_report(rep, *, mode=None):
    """Normalize layout output into a compact, truthful agent-facing summary."""
    return {
        "mode": mode or rep.get("mode", "skipped"),
        "laid_out": bool(rep.get("laid_out", False)),
        "nodes_moved": int(rep.get("nodes_moved", rep.get("nodes_laid_out", 0))),
        "existing_nodes_moved": int(rep.get("existing_nodes_moved", 0)),
        "overlaps_remaining": int(rep.get("overlaps_after", 0)),
        "backward_links": int(rep.get("backward_links", 0)),
        "frames_preserved": bool(rep.get("frames_preserved", True)),
    }


def finalize_generated_tree(tree, *, force=False, ui_scale=None):
    """Unified coordinate-only L->R finalizer for brand-new generated node graphs (preference-aware)."""
    if not force and not setting.enabled():
        return compact_layout_report({"laid_out": False, "mode": "disabled"})
    if not layout.is_layoutable_tree(tree):
        return compact_layout_report({"laid_out": False, "mode": "skipped"})
    scale = layout.current_ui_scale() if ui_scale is None else float(ui_scale)
    rep = layout.arrange_node_tree(tree, ui_scale=scale, preserve_frames=True)
    return compact_layout_report({"laid_out": rep["nodes_laid_out"] > 0, "mode": "full", **rep})


def _safe_arrange(tree, fn):
    """Run ``fn()`` and restore original node locations if layout raises unexpectedly."""
    saved = [(n, layout.node_location_abs(n)) for n in getattr(tree, "nodes", ())]
    try:
        return fn()
    except Exception:
        for n, xy in saved:
            try:
                layout.set_node_location_abs(n, xy)
            except Exception:  # noqa: BLE001
                pass
        raise


def auto_layout_after_edit(
    tree,
    before_snapshot=None,
    *,
    force=False,
    explicit_locations=None,
    ui_scale=None,
):
    """Auto-arrange ``tree`` left-to-right if newly created or overlapping after an edit.

    Preserves deliberate artist layouts:
    - Brand-new trees (``before_snapshot is None``): laid out when overlapping, stacked at ``(0, 0)``,
      or majority backward-flowing without explicit locations.
    - Existing clean artist trees (``> 2`` pre-existing nodes): adding a few unplaced nodes moves
      ONLY those new nodes (as rigid L->R sub-blocks); existing artist positions remain untouched.
    - Starter trees (``<= 2`` pre-existing nodes) or full rebuilds (cleared/replaced identities or
      majority new nodes): full left-to-right arrange preserving artist frames.
    """
    if not force and not setting.enabled():
        return {"laid_out": False, "mode": "disabled", "nodes_moved": 0, "existing_nodes_moved": 0}
    if not layout.is_layoutable_tree(tree):
        return {"laid_out": False, "mode": "skipped", "nodes_moved": 0, "existing_nodes_moved": 0}

    default_scale = layout.current_ui_scale() if ui_scale is None else float(ui_scale)
    real_nodes = [n for n in tree.nodes if n.bl_idname != "NodeFrame"]
    if len(real_nodes) < 2:
        return {"laid_out": False, "mode": "trivial", "nodes_moved": 0, "existing_nodes_moved": 0}

    explicit = set(explicit_locations or ())

    if before_snapshot is None:
        scale = default_scale
        overlaps = layout.find_overlaps(tree, ui_scale=scale, nodes=real_nodes)
        zero_nodes = [n for n in real_nodes if n.name not in explicit and _node_is_zero_origin(n)]
        if force or overlaps or len(zero_nodes) >= 2 or (not explicit and _has_backward_flow(tree)):
            rep = _safe_arrange(tree, lambda: layout.arrange_node_tree(tree, ui_scale=scale))
            return {"laid_out": True, "mode": "full", "existing_nodes_moved": 0, **rep}
        return {"laid_out": False, "mode": "already_clean", "nodes_moved": 0, "existing_nodes_moved": 0}

    before_pos, before_uids, before_links, snap_scale, _had_before = _unpack_snapshot(before_snapshot, default_scale)
    scale = snap_scale if ui_scale is None else float(ui_scale)

    cur_links = _link_signature(tree)
    new_nodes = []
    replaced_count = 0
    for n in real_nodes:
        if n.name not in before_pos:
            new_nodes.append(n)
        elif before_uids and before_uids.get(n.name) != _node_uid(n):
            new_nodes.append(n)
            replaced_count += 1

    links_changed = cur_links != before_links
    # Fast path for unchanged trees (zero overlap scan!)
    if not new_nodes and not links_changed and not force:
        return {"laid_out": False, "mode": "unchanged", "nodes_moved": 0, "existing_nodes_moved": 0}

    overlaps = layout.find_overlaps(tree, ui_scale=scale, nodes=real_nodes)
    if not new_nodes and not force:
        if links_changed and overlaps and (len(before_pos) <= 2 or layout.has_zero_stacked_linked_nodes(tree)):
            rep = _safe_arrange(tree, lambda: layout.arrange_node_tree(tree, ui_scale=scale))
            return {"laid_out": True, "mode": "full", "existing_nodes_moved": len(before_pos), **rep}
        return {"laid_out": False, "mode": "unchanged", "nodes_moved": 0, "existing_nodes_moved": 0}

    new_names = [n.name for n in new_nodes]
    unplaced_new = [n.name for n in new_nodes if n.name not in explicit]
    new_set = set(new_names)
    overlap_hits_new = any(a in new_set or b in new_set for a, b in overlaps)
    unplaced_at_origin = [n.name for n in new_nodes if n.name not in explicit and _node_is_zero_origin(n)]

    if not force and not overlap_hits_new and not unplaced_at_origin:
        if not (len(before_pos) <= 2 and overlaps):
            return {"laid_out": False, "mode": "explicit_clean", "nodes_moved": 0, "existing_nodes_moved": 0}

    # Respect existing artist trees (>2 nodes): only full-reflow starter trees or genuine full rebuilds.
    is_rebuilt = replaced_count >= max(2, len(before_pos)) or (len(new_nodes) >= len(before_pos) and len(new_nodes) >= 3)
    if force or len(before_pos) <= 2 or is_rebuilt:
        rep = _safe_arrange(tree, lambda: layout.arrange_node_tree(tree, ui_scale=scale))
        return {"laid_out": True, "mode": "full", "existing_nodes_moved": max(0, len(before_pos) - replaced_count), **rep}

    targets = unplaced_new or new_names
    placed = _safe_arrange(tree, lambda: layout.place_new_nodes_locally(tree, targets, ui_scale=scale))
    after_overlaps = len(layout.find_overlaps(tree, ui_scale=scale, nodes=real_nodes))
    return {
        "laid_out": placed > 0,
        "mode": "local",
        "nodes_laid_out": placed,
        "nodes_moved": placed,
        "existing_nodes_moved": 0,
        "overlaps_before": len(overlaps),
        "overlaps_after": after_overlaps,
        "backward_links": 0,
        "frames_preserved": True,
    }


class ScriptPass:
    """Lazy-snapshot auto-layout pass for ``angelo_execute_python`` (runs inside the script's Undo step)."""

    def __init__(self, bpy_mod):
        self._enabled = setting.enabled()
        self.known = set()
        self.before = {}
        self.ui_scale = layout.current_ui_scale(bpy_mod)
        if not self._enabled:
            return
        try:
            for idx, tree in enumerate(iter_local_node_trees(bpy_mod)):
                key = _tree_key(tree)
                self.known.add(key)
                if idx < MAX_SCRIPT_TREES:
                    try:
                        self.before[key] = snapshot_tree(tree, ui_scale=self.ui_scale, compute_overlaps=False)
                    except _SKIPPED:
                        continue
        except _SKIPPED:
            pass

    def finish(self, bpy_mod, *, skip=False, detailed=False):
        """Auto-arrange created/overlapping node trees; returns count (or summary dict when ``detailed=True``)."""
        summary = {"trees_arranged": 0, "trees": [], "nodes_moved": 0}
        if skip or not self._enabled:
            return summary if detailed else 0
        try:
            trees = list(iter_local_node_trees(bpy_mod))
        except _SKIPPED:
            return summary if detailed else 0
        for tree in trees:
            try:
                key = _tree_key(tree)
                if key not in self.known:
                    rep = auto_layout_after_edit(tree, before_snapshot=None, force=False, ui_scale=self.ui_scale)
                elif key in self.before:
                    rep = auto_layout_after_edit(tree, before_snapshot=self.before[key], force=False, ui_scale=self.ui_scale)
                else:
                    continue
                if rep.get("laid_out"):
                    summary["trees_arranged"] += 1
                    summary["nodes_moved"] += int(rep.get("nodes_moved", rep.get("nodes_laid_out", 0)))
                    if len(summary["trees"]) < 12:
                        summary["trees"].append(str(getattr(tree, "name", "")))
            except _SKIPPED:
                continue
        return summary if detailed else summary["trees_arranged"]


def snapshot_stage_tree_keys(stage):
    """Capture ``_tree_key`` set of node trees currently owned by ``stage`` (O(owned_ids))."""
    keys = set()
    for block in getattr(stage, "owned_ids", ()) or ():
        nt = block if layout.is_layoutable_tree(block) else getattr(block, "node_tree", None)
        if layout.is_layoutable_tree(nt):
            keys.add(_tree_key(nt))
    scene = getattr(stage, "scene", None)
    if scene is not None:
        for ct in compositor_stack.groups(scene):
            if layout.is_layoutable_tree(ct):
                keys.add(_tree_key(ct))
    return keys


def auto_layout_stage_trees(stage, before_keys, *, ui_scale=None):
    """Synchronous in-stage finalizer for newly created stacked trees (covers all studio actions)."""
    if not setting.enabled():
        return 0
    scale = layout.current_ui_scale() if ui_scale is None else float(ui_scale)
    seen, arranged = set(), 0
    candidates = []
    for block in tuple(getattr(stage, "owned_ids", ()) or ()):
        nt = block if layout.is_layoutable_tree(block) else getattr(block, "node_tree", None)
        if layout.is_layoutable_tree(nt):
            candidates.append(nt)
    scene = getattr(stage, "scene", None)
    if scene is not None:
        candidates.extend(t for t in compositor_stack.groups(scene) if layout.is_layoutable_tree(t))
    for tree in candidates:
        key = _tree_key(tree)
        if key in seen or key in before_keys:
            continue
        seen.add(key)
        if layout.has_zero_stacked_linked_nodes(tree):
            rep = layout.arrange_node_tree(tree, ui_scale=scale)
            if rep.get("nodes_laid_out", 0) > 0:
                arranged += 1
    return arranged


def auto_layout_live_trees(bpy_mod, before_keys=None):
    """Synchronous in-Undo finalizer for live corner cards right before ``card_ctx.push_undo``."""
    if not setting.enabled():
        return 0
    scale = layout.current_ui_scale(bpy_mod)
    prior = set(before_keys or ())
    arranged = 0
    try:
        for tree in iter_local_node_trees(bpy_mod):
            if prior and _tree_key(tree) in prior:
                continue
            if layout.has_zero_stacked_linked_nodes(tree):
                rep = layout.arrange_node_tree(tree, ui_scale=scale)
                if rep.get("nodes_laid_out", 0) > 0:
                    arranged += 1
    except _SKIPPED:
        pass
    return arranged


def apply_patch_layout_step(tree, step, *, ui_scale=None):
    """Execute one explicit ``node_graph_patch`` ``{'op': 'layout'}`` step."""
    if step.get("frames") or step.get("reroutes"):
        from . import node_graph_coauthor
        return node_graph_coauthor.tidy_and_frame_node_tree(
            tree, add_frames=bool(step.get("frames")), add_reroutes=bool(step.get("reroutes")),
        )
    return layout.arrange_node_tree(tree, ui_scale=ui_scale)


def finish_patch_layout(
    tree,
    before_snap,
    params,
    explicit_locs,
    created_groups,
    explicit_layout_rep=None,
    *,
    edits_since_layout=0,
    ui_scale=None,
):
    """Finalize automatic left-to-right layout for ``apply_node_graph_patch`` with truthful readback."""
    scale = layout.current_ui_scale() if ui_scale is None else float(ui_scale)
    if explicit_layout_rep is not None and edits_since_layout == 0:
        laid_out = int(explicit_layout_rep.get("nodes_laid_out", 0)) > 0
        return compact_layout_report({"laid_out": laid_out, "mode": "explicit", **explicit_layout_rep})
    if not params.get("auto_layout", True):
        return compact_layout_report({"laid_out": False, "mode": "disabled"})
    rep = auto_layout_after_edit(tree, before_snap, explicit_locations=explicit_locs, ui_scale=scale)
    for sub_g in created_groups:
        auto_layout_after_edit(sub_g, before_snapshot=None, ui_scale=scale)
    return compact_layout_report(rep)
