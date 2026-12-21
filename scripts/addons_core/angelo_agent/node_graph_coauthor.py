# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Artist-Editable Node-Graph Co-Authoring Engine (v3.2.0).

Turns generated or edited Geometry Nodes and OpenPBR / MaterialX Shader graphs into clean,
studio-grade, artist-editable node networks:
- Sugiyama-style topological layered DAG auto-layout with barycenter crossing reduction
- Color-coded semantic ``NodeFrame`` grouping (Inputs, Textures/Detail, Geometry, Shading/OpenPBR, Output)
- Automatic ``NodeReroute`` bus insertion for long edges spanning >= 2 layers
- Typed ``tree.interface`` artist slider exposure (with ``min``/``max``/``subtype`` & collapsible panels)
- One-click OpenPBR artist wrapper node group generation
"""

from collections import defaultdict, deque

try:
    import bpy
    from bpy.props import BoolProperty
except ImportError:
    bpy = None

STAGE_META = {
    "INPUTS": ("Inputs & Controls", (0.20, 0.28, 0.38)),
    "TEXTURE": ("Textures & Detail", (0.36, 0.28, 0.18)),
    "GEOMETRY": ("Geometry & Procedural", (0.20, 0.34, 0.24)),
    "SHADING": ("Shading & OpenPBR", (0.30, 0.22, 0.36)),
    "OUTPUT": ("Output", (0.24, 0.24, 0.24)),
}

_SOCKET_TYPE_MAP = {
    "FLOAT": "NodeSocketFloat",
    "INT": "NodeSocketInt",
    "BOOL": "NodeSocketBool",
    "COLOR": "NodeSocketColor",
    "VECTOR": "NodeSocketVector",
    "SHADER": "NodeSocketShader",
    "GEOMETRY": "NodeSocketGeometry",
}


def classify_node_stage(bl_idname, label=""):
    """Classify a Blender node bl_idname into a clean artist-facing semantic frame stage."""
    bid = str(bl_idname or "")
    up = bid.upper()
    if "OUTPUT" in up:
        return "OUTPUT"
    if bid in {"NodeGroupInput", "ShaderNodeTexCoord", "ShaderNodeNewGeometry", "ShaderNodeValue",
               "ShaderNodeRGB", "ShaderNodeAttribute", "FunctionNodeInputInt", "FunctionNodeInputBool",
               "FunctionNodeInputVector", "GeometryNodeInputPosition", "GeometryNodeInputNormal",
               "GeometryNodeInputNamedAttribute"} or "INPUT" in up:
        return "INPUTS"
    if "TEX" in up or "BUMP" in up or "NORMALMAP" in up or "VALTORGB" in up or "MAPPING" in up:
        return "TEXTURE"
    if "BSDF" in up or "SHADER" in up and ("MIX" in up or "EMISSION" in up or "OPENPBR" in up or "MATERIAL" in up):
        return "SHADING"
    if bid.startswith("GeometryNode") or bid.startswith("FunctionNode"):
        return "GEOMETRY"
    if "BSDF" in up or "EMISSION" in up or "SUBSURFACE" in up:
        return "SHADING"
    return "TEXTURE" if bid.startswith("ShaderNode") else "GEOMETRY"


def compute_dag_layout(node_ids, edges, *, col_step=290.0, row_step=230.0):
    """Compute non-overlapping layered (x, y) positions & long-edge metadata for any directed graph.

    Args:
        node_ids: Iterable of unique node identifiers.
        edges: Iterable of ``(src_id, dst_id)`` directed links.
    Returns:
        dict with ``positions`` (``{id: (x, y)}``), ``layers`` (``{id: int}``),
        ``columns`` (``list[list[id]]``), and ``long_edges`` (``list[(src, dst, span)]``).
    """
    ids = list(dict.fromkeys(node_ids))
    if not ids:
        return {"positions": {}, "layers": {}, "columns": [], "long_edges": []}
    id_set = set(ids)
    preds = defaultdict(list)
    succs = defaultdict(list)
    indeg = {nid: 0 for nid in ids}
    valid_edges = []
    for u, v in edges:
        if u in id_set and v in id_set and u != v:
            valid_edges.append((u, v))
            if v not in succs[u]:
                succs[u].append(v)
                preds[v].append(u)
                indeg[v] += 1

    # Longest-path Kahn layering (breaks any cycles deterministically)
    layers = {nid: 0 for nid in ids}
    q = deque(nid for nid in ids if indeg[nid] == 0)
    visited = set()
    rem_deg = dict(indeg)
    while len(visited) < len(ids):
        if not q:
            # Break cycle by picking remaining unvisited node with smallest residual indegree
            nxt = min((nid for nid in ids if nid not in visited), key=lambda k: rem_deg[k])
            q.append(nxt)
        u = q.popleft()
        if u in visited:
            continue
        visited.add(u)
        for v in succs[u]:
            if layers[v] < layers[u] + 1:
                layers[v] = layers[u] + 1
            rem_deg[v] = max(0, rem_deg[v] - 1)
            if rem_deg[v] == 0 and v not in visited:
                q.append(v)

    max_l = max(layers.values()) if layers else 0
    cols = [[] for _ in range(max_l + 1)]
    for nid in ids:
        cols[layers[nid]].append(nid)

    # Two-pass barycenter crossing reduction (forward + backward sweep)
    order_idx = {nid: i for col in cols for i, nid in enumerate(col)}
    for _ in range(2):
        for l_i in range(1, len(cols)):
            def _pred_bary(nid):
                ps = [order_idx[p] for p in preds[nid] if p in order_idx]
                return (sum(ps) / len(ps)) if ps else float(order_idx[nid])
            cols[l_i].sort(key=_pred_bary)
            for idx, nid in enumerate(cols[l_i]):
                order_idx[nid] = idx
        for l_i in range(len(cols) - 2, -1, -1):
            def _succ_bary(nid):
                ss = [order_idx[s] for s in succs[nid] if s in order_idx]
                return (sum(ss) / len(ss)) if ss else float(order_idx[nid])
            cols[l_i].sort(key=_succ_bary)
            for idx, nid in enumerate(cols[l_i]):
                order_idx[nid] = idx

    # Center each column vertically around y = 0 for clean visual balance
    positions = {}
    for l_i, col in enumerate(cols):
        x = float(l_i) * float(col_step)
        n_c = len(col)
        y_top = 0.5 * (n_c - 1) * float(row_step)
        for r_i, nid in enumerate(col):
            positions[nid] = (round(x, 1), round(y_top - r_i * float(row_step), 1))

    long_edges = []
    for u, v in valid_edges:
        span = layers[v] - layers[u]
        if span >= 2:
            long_edges.append((u, v, span))

    return {"positions": positions, "layers": layers, "columns": cols, "long_edges": long_edges}


def layout_positions_only(tree, *, col_step=290.0, row_step=230.0):
    """Assign clean non-overlapping DAG positions to ``tree.nodes`` without adding/removing nodes."""
    real_nodes = [n for n in tree.nodes if n.bl_idname not in {"NodeFrame", "NodeReroute"}]
    ids = [n.name for n in real_nodes]
    edges = [(lk.from_node.name, lk.to_node.name) for lk in tree.links if lk.from_node and lk.to_node]
    plan = compute_dag_layout(ids, edges, col_step=col_step, row_step=row_step)
    for n in real_nodes:
        if n.name in plan["positions"]:
            n.location = plan["positions"][n.name]
    return plan


def tidy_and_frame_node_tree(tree, *, add_frames=True, add_reroutes=True, col_step=290.0, row_step=230.0):
    """Auto-layout a Blender NodeTree with semantic ``NodeFrame`` groups and ``NodeReroute`` buses."""
    # Remove any prior Angelo auto-frames before re-framing cleanly
    if add_frames:
        for n in list(tree.nodes):
            if n.bl_idname == "NodeFrame" and str(n.name).startswith("AngeloFrame_"):
                for child in tree.nodes:
                    if child.parent == n:
                        child.parent = None
                tree.nodes.remove(n)

    real_nodes = [n for n in tree.nodes if n.bl_idname not in {"NodeFrame", "NodeReroute"}]
    by_name = {n.name: n for n in real_nodes}
    ids = [n.name for n in real_nodes]
    edges = [(lk.from_node.name, lk.to_node.name) for lk in tree.links
             if lk.from_node and lk.to_node and lk.from_node.name in by_name and lk.to_node.name in by_name]
    plan = compute_dag_layout(ids, edges, col_step=col_step, row_step=row_step)
    for nid, (x, y) in plan["positions"].items():
        node = by_name[nid]
        # Preserve artist-authored custom NodeFrames; only unparent prior Angelo auto-frames.
        if node.parent is not None and str(node.parent.name).startswith("AngeloFrame_"):
            node.parent = None
        if node.parent is None:
            node.location = (x, y)

    reroutes_added = 0
    if add_reroutes and plan["long_edges"]:
        # Insert clean horizontal bus reroutes along links spanning >= 2 layers
        long_pairs = {(u, v): span for u, v, span in plan["long_edges"]}
        bus_y = min((y for _, y in plan["positions"].values()), default=0.0) - row_step * 0.75
        snapshot_links = list(tree.links)
        for lk in snapshot_links:
            if not (lk.from_node and lk.to_node):
                continue
            key = (lk.from_node.name, lk.to_node.name)
            if key not in long_pairs:
                continue
            src_sock, dst_sock = lk.from_socket, lk.to_socket
            l0, l1 = plan["layers"][key[0]], plan["layers"][key[1]]
            tree.links.remove(lk)
            prev_sock = src_sock
            for step_l in range(l0 + 1, l1):
                rr = tree.nodes.new("NodeReroute")
                rr.location = (float(step_l) * float(col_step), round(bus_y, 1))
                tree.links.new(prev_sock, rr.inputs[0])
                prev_sock = rr.outputs[0]
                reroutes_added += 1
            tree.links.new(prev_sock, dst_sock)
            bus_y -= 36.0

    frames_added = 0
    if add_frames:
        by_stage = defaultdict(list)
        for n in real_nodes:
            if n.parent is not None:
                continue  # Keep nodes inside user-authored frames untouched.
            by_stage[classify_node_stage(n.bl_idname, getattr(n, "label", ""))].append(n)
        for stage, members in by_stage.items():
            if not members:
                continue
            label, color = STAGE_META.get(stage, (stage.title(), (0.25, 0.25, 0.25)))
            frame = tree.nodes.new("NodeFrame")
            frame.name = f"AngeloFrame_{stage}"
            frame.label = label
            frame.use_custom_color = True
            frame.color = color
            for m in members:
                m.parent = frame
            frames_added += 1

    return {
        "nodes_laid_out": len(real_nodes),
        "frames_added": frames_added,
        "reroutes_added": reroutes_added,
        "layers": len(plan["columns"]),
    }


def expose_artist_sliders(tree, specs, *, panel_name="Artist Controls", modifier=None):
    """Expose typed artist-friendly sliders onto ``tree.interface`` and wire them to target sockets.

    Each item in ``specs`` is a dict:
        ``{"name": "Roughness", "type": "FLOAT", "subtype": "FACTOR", "default": 0.4,
           "min": 0.0, "max": 1.0, "node": "Principled BSDF", "socket": "Roughness"}``
    """
    panel = None
    if panel_name and hasattr(tree.interface, "new_panel"):
        existing_panels = {
            item.name: item for item in tree.interface.items_tree
            if getattr(item, "item_type", "") == "PANEL"
        }
        panel = existing_panels.get(panel_name) or tree.interface.new_panel(panel_name)

    group_in = next((n for n in tree.nodes if n.bl_idname == "NodeGroupInput"), None)
    if group_in is None:
        group_in = tree.nodes.new("NodeGroupInput")
        group_in.location = (-360.0, 0.0)

    existing_socks = {
        item.name: item for item in tree.interface.items_tree
        if getattr(item, "item_type", "") == "SOCKET" and getattr(item, "in_out", "") == "INPUT"
    }
    exposed = []
    for sp in specs:
        sname = str(sp["name"])
        stype = _SOCKET_TYPE_MAP.get(str(sp.get("type", "FLOAT")).upper(), "NodeSocketFloat")
        sock = existing_socks.get(sname)
        if sock is None:
            sock = tree.interface.new_socket(name=sname, in_out="INPUT", socket_type=stype, parent=panel)
        if "subtype" in sp and hasattr(sock, "subtype"):
            try:
                sock.subtype = str(sp["subtype"])
            except Exception:
                pass
        if "min" in sp and hasattr(sock, "min_value"):
            sock.min_value = sp["min"]
        if "max" in sp and hasattr(sock, "max_value"):
            sock.max_value = sp["max"]
        if "default" in sp and hasattr(sock, "default_value"):
            sock.default_value = sp["default"]
        if "description" in sp and hasattr(sock, "description"):
            sock.description = str(sp["description"])

        # Wire Group Input -> target node socket if specified
        t_node = tree.nodes.get(sp.get("node", "")) if sp.get("node") else None
        t_sock = t_node.inputs.get(sp.get("socket", "")) if (t_node is not None and sp.get("socket")) else None
        out_sock = group_in.outputs.get(sname)
        if out_sock is not None and t_sock is not None:
            tree.links.new(out_sock, t_sock)

        # Sync modifier input default if a Geometry Nodes modifier is passed
        if modifier is not None and "default" in sp:
            ident = getattr(sock, "identifier", None)
            if ident:
                try:
                    props_in = getattr(getattr(modifier, "properties", None), "inputs", None)
                    if props_in is not None and hasattr(props_in, ident):
                        getattr(props_in, ident).value = sp["default"]
                    else:
                        modifier[ident] = sp["default"]
                except Exception:
                    pass
        exposed.append({"name": sname, "identifier": getattr(sock, "identifier", ""), "type": stype})
    return exposed


def build_coauthored_openpbr_group(mat, *, group_name=None, params=None):
    """Build a cleanly framed, artist-editable OpenPBR Shader Node Group with exposed sliders."""
    if bpy is None:
        raise RuntimeError("build_coauthored_openpbr_group requires Blender.")
    gname = str(group_name or f"{mat.name}_OpenPBR_Controls")
    ng = bpy.data.node_groups.new(gname, "ShaderNodeTree")
    ng.interface.new_socket(name="Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    g_in = ng.nodes.new("NodeGroupInput")
    g_out = ng.nodes.new("NodeGroupOutput")
    bsdf = ng.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.name = "OpenPBR_BSDF"
    ng.links.new(bsdf.outputs["BSDF"], g_out.inputs["Shader"])

    p = dict(params or {})
    bc = tuple(p.get("base_color", (0.72, 0.72, 0.75, 1.0)))[:4]
    specs = [
        {"name": "Base Color", "type": "COLOR", "default": bc, "node": bsdf.name, "socket": "Base Color"},
        {"name": "Metallic", "type": "FLOAT", "subtype": "FACTOR", "min": 0.0, "max": 1.0,
         "default": float(p.get("base_metalness", 0.0)), "node": bsdf.name, "socket": "Metallic"},
        {"name": "Roughness", "type": "FLOAT", "subtype": "FACTOR", "min": 0.0, "max": 1.0,
         "default": float(p.get("specular_roughness", 0.35)), "node": bsdf.name, "socket": "Roughness"},
        {"name": "IOR", "type": "FLOAT", "min": 1.0, "max": 2.6,
         "default": float(p.get("specular_ior", 1.5)), "node": bsdf.name, "socket": "IOR"},
        {"name": "Coat Weight", "type": "FLOAT", "subtype": "FACTOR", "min": 0.0, "max": 1.0,
         "default": float(p.get("coat_weight", 0.0)), "node": bsdf.name, "socket": "Coat Weight"},
        {"name": "Sheen Weight", "type": "FLOAT", "subtype": "FACTOR", "min": 0.0, "max": 1.0,
         "default": float(p.get("fuzz_weight", 0.0)), "node": bsdf.name, "socket": "Sheen Weight"},
        {"name": "Transmission", "type": "FLOAT", "subtype": "FACTOR", "min": 0.0, "max": 1.0,
         "default": float(p.get("transmission_weight", 0.0)), "node": bsdf.name, "socket": "Transmission Weight"},
    ]
    exposed = expose_artist_sliders(ng, specs, panel_name="OpenPBR Surface")
    layout_info = tidy_and_frame_node_tree(ng, add_frames=True, add_reroutes=True)

    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    gnode = nt.nodes.new("ShaderNodeGroup")
    gnode.node_tree = ng
    gnode.name = "OpenPBR_Artist_Node"
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(gnode.outputs["Shader"], out.inputs["Surface"])
    tidy_and_frame_node_tree(nt, add_frames=True, add_reroutes=False)
    return {"group": ng.name, "sliders": exposed, "layout": layout_info}


if bpy is not None:
    class ANGELO_OT_node_graph_coauthor_tidy(bpy.types.Operator):
        bl_idname = "angelo.node_graph_coauthor_tidy"
        bl_label = "Tidy, Frame & Reroute Node Graph"
        bl_description = "Organize the active Shader or Geometry Nodes graph with semantic frames and reroutes"
        bl_options = {"REGISTER", "UNDO"}
        add_frames: BoolProperty(name="Semantic Frames", default=True)
        add_reroutes: BoolProperty(name="Bus Reroutes", default=True)

        def execute(self, context):
            tree = None
            space = getattr(context, "space_data", None)
            if space is not None and getattr(space, "type", "") == "NODE_EDITOR":
                tree = getattr(space, "edit_tree", None) or getattr(space, "node_tree", None)
            if tree is None and context.active_object is not None:
                obj = context.active_object
                gn = next((m.node_group for m in obj.modifiers if m.type == "NODES" and m.node_group), None)
                if gn is not None:
                    tree = gn
                elif getattr(obj, "active_material", None) and obj.active_material.use_nodes:
                    tree = obj.active_material.node_tree
            if tree is None:
                self.report({"ERROR"}, "No active Geometry Nodes or Shader node tree found.")
                return {"CANCELLED"}
            from .ui_text import rpt_
            rep = tidy_and_frame_node_tree(tree, add_frames=self.add_frames, add_reroutes=self.add_reroutes)
            self.report({"INFO"}, rpt_("Laid out {nodes} nodes ({frames} frames, {reroutes} reroutes).", nodes=rep["nodes_laid_out"], frames=rep["frames_added"], reroutes=rep["reroutes_added"]))
            return {"FINISHED"}

    COAUTHOR_CLASSES = (ANGELO_OT_node_graph_coauthor_tidy,)
else:
    COAUTHOR_CLASSES = ()
