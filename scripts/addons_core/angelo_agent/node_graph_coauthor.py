# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Artist-Editable Node-Graph Co-Authoring Engine (v3.2.0 / v4.1.0 hardened).

Turns generated or edited Geometry Nodes, Shader, Compositor, World, and Texture graphs into
studio-grade, artist-editable networks while strictly preserving graph semantics:
- Delegates layout to ``node_graph_layout`` (Sugiyama DAG + PAV centered packing + native bounds)
- Color-coded semantic ``NodeFrame`` grouping applied BEFORE frame-aware layout (zero overlapping frames)
- Owned frame metadata preserves artist-customized frames instead of blindly deleting them
- Semantics-preserving ``NodeReroute`` bus insertion (preserves ``is_muted``, skips multi-input & hidden
  sockets, rolls back cleanly on failure)
- Typed ``tree.interface`` artist slider exposure & one-click OpenPBR artist wrapper node group
"""

from collections import defaultdict

from . import compositor_stack, node_graph_layout as _layout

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
_AUTO_FRAME_KEY = "angelo_auto_frame"
_AUTO_FRAME_LABEL_KEY = "angelo_auto_label"
_KNOWN_STAGE_LABELS = frozenset(label for label, _col in STAGE_META.values())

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
    if "BSDF" in up or ("SHADER" in up and ("MIX" in up or "EMISSION" in up or "OPENPBR" in up or "MATERIAL" in up)):
        return "SHADING"
    if bid.startswith("GeometryNode") or bid.startswith("FunctionNode"):
        return "GEOMETRY"
    if "BSDF" in up or "EMISSION" in up or "SUBSURFACE" in up:
        return "SHADING"
    return "TEXTURE" if bid.startswith("ShaderNode") else "GEOMETRY"


def compute_dag_layout(node_ids, edges, *, col_step=290.0, row_step=230.0, **kwargs):
    """Compute non-overlapping left-to-right layered ``(x, y)`` positions & long-edge metadata."""
    return _layout.compute_dag_layout(node_ids, edges, col_step=col_step, row_step=row_step, **kwargs)


def layout_positions_only(tree, *, col_step=290.0, row_step=230.0):
    """Assign clean size-aware non-overlapping left-to-right DAG positions without adding/removing nodes."""
    x_gap = max(60.0, float(col_step) - 200.0)
    y_gap = max(36.0, float(row_step) - 186.0)
    rep = _layout.arrange_node_tree(tree, x_gap=x_gap, y_gap=y_gap)
    return {
        "positions": rep.get("positions", {}),
        "layers": rep.get("layers_map", {}),
        "columns": rep.get("columns", []),
        "long_edges": rep.get("long_edges", []),
    }


def _is_unmodified_auto_frame(frame):
    """True only when ``frame`` is an Angelo-generated frame that the artist has NOT customized."""
    if getattr(frame, "bl_idname", "") != "NodeFrame":
        return False
    cur_label = str(getattr(frame, "label", "") or "")
    try:
        if _AUTO_FRAME_KEY in frame.keys():
            orig_label = str(frame.get(_AUTO_FRAME_LABEL_KEY, ""))
            return (not orig_label) or cur_label == orig_label
    except Exception:  # noqa: BLE001
        pass
    return str(getattr(frame, "name", "")).startswith("AngeloFrame_") and cur_label in _KNOWN_STAGE_LABELS


def _reroute_eligible(lk):
    """Only reroute simple non-multi-input visible links whose semantics are 100% preservable."""
    src_s, dst_s = getattr(lk, "from_socket", None), getattr(lk, "to_socket", None)
    if src_s is None or dst_s is None:
        return False
    if getattr(src_s, "hide", False) or getattr(dst_s, "hide", False):
        return False
    if getattr(dst_s, "is_multi_input", False):
        return False  # Never alter Geometry Nodes multi-input evaluation order.
    if getattr(lk, "is_valid", True) is False:
        return False
    return True


def tidy_and_frame_node_tree(tree, *, add_frames=True, add_reroutes=True, col_step=290.0, row_step=230.0):
    """Organize ``tree`` left-to-right with non-overlapping semantic frames & semantics-preserving reroutes."""
    if not _layout.is_layoutable_tree(tree):
        return {"nodes_laid_out": 0, "frames_added": 0, "reroutes_added": 0, "layers": 0}

    # 1. Remove only unmodified prior Angelo auto-frames (preserve any artist-edited frame).
    if add_frames:
        for n in list(tree.nodes):
            if _is_unmodified_auto_frame(n):
                for child in tree.nodes:
                    if getattr(child, "parent", None) == n:
                        child.parent = None
                tree.nodes.remove(n)

    x_gap = max(60.0, float(col_step) - 200.0)
    y_gap = max(36.0, float(row_step) - 186.0)
    scale = _layout.current_ui_scale()

    # 2. Assign stage frames BEFORE frame-aware layout so frames reserve proper margins and never overlap.
    frames_added = 0
    if add_frames:
        unframed = [
            n for n in tree.nodes
            if n.bl_idname not in {"NodeFrame", "NodeReroute"} and getattr(n, "parent", None) is None
        ]
        by_stage = defaultdict(list)
        for n in unframed:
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
            try:
                frame[_AUTO_FRAME_KEY] = True
                frame[_AUTO_FRAME_LABEL_KEY] = label
            except Exception:  # noqa: BLE001
                pass
            for m in members:
                m.parent = frame
            frames_added += 1

    # 3. Run hierarchical size-aware layout with preserve_frames=True (zero frame-to-frame overlap).
    rep = _layout.arrange_node_tree(tree, x_gap=x_gap, y_gap=y_gap, ui_scale=scale, preserve_frames=True)
    real_nodes = [n for n in tree.nodes if n.bl_idname not in {"NodeFrame", "NodeReroute"}]
    columns = rep.get("columns", [])

    # Derive visual column indices & true centers directly from final node X positions (works across framed nodes too)
    rects = {n.name: _layout.node_rect(n, ui_scale=scale) for n in real_nodes}
    ymin = min((_layout.node_rect(n, ui_scale=scale)[1] for n in tree.nodes), default=0.0)
    sorted_by_x = sorted(real_nodes, key=lambda n: rects[n.name][0])
    node_col = {}
    col_bounds = []  # [xmin, xmax]
    for n in sorted_by_x:
        x0, _y0, x1, _y1 = rects[n.name]
        if not col_bounds or x0 > col_bounds[-1][1] + 20.0:
            col_bounds.append([x0, x1])
        else:
            col_bounds[-1][0] = min(col_bounds[-1][0], x0)
            col_bounds[-1][1] = max(col_bounds[-1][1], x1)
        node_col[n.name] = len(col_bounds) - 1
    col_x = {idx: 0.5 * (b[0] + b[1]) for idx, b in enumerate(col_bounds)}

    # 4. Semantics-preserving reroute bus insertion (preserves is_muted, skips multi-input, atomic per link)
    reroutes_added = 0
    if add_reroutes and len(col_bounds) >= 3:
        bus_y = ymin - max(64.0, y_gap * 1.5)
        snapshot_links = list(tree.links)
        for lk in snapshot_links:
            if not (getattr(lk, "from_node", None) and getattr(lk, "to_node", None)):
                continue
            if not _reroute_eligible(lk):
                continue
            u_name, v_name = lk.from_node.name, lk.to_node.name
            if u_name not in node_col or v_name not in node_col:
                continue
            l0, l1 = node_col[u_name], node_col[v_name]
            if l1 - l0 < 2:
                continue
            src_sock, dst_sock = lk.from_socket, lk.to_socket
            was_muted = bool(getattr(lk, "is_muted", False))
            created_rr = []
            try:
                tree.links.remove(lk)
                prev_sock = src_sock
                for step_l in range(l0 + 1, l1):
                    rr = tree.nodes.new("NodeReroute")
                    created_rr.append(rr)
                    rx = col_x.get(step_l, float(step_l) * float(col_step))
                    _layout.set_node_location_abs(rr, (round(rx, 1), round(bus_y, 1)))
                    seg = tree.links.new(prev_sock, rr.inputs[0])
                    if was_muted and hasattr(seg, "is_muted"):
                        seg.is_muted = True
                    prev_sock = rr.outputs[0]
                tail = tree.links.new(prev_sock, dst_sock)
                if was_muted and hasattr(tail, "is_muted"):
                    tail.is_muted = True
                reroutes_added += len(created_rr)
                bus_y -= 36.0
            except Exception:  # noqa: BLE001
                for rr in created_rr:
                    try:
                        tree.nodes.remove(rr)
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    restored = tree.links.new(src_sock, dst_sock)
                    if was_muted and hasattr(restored, "is_muted"):
                        restored.is_muted = True
                except Exception:  # noqa: BLE001
                    pass

    return {
        "nodes_laid_out": len(real_nodes),
        "frames_added": frames_added,
        "reroutes_added": reroutes_added,
        "layers": len(columns),
        "overlaps_after": rep.get("overlaps_after", 0),
        "backward_links": rep.get("backward_links", 0),
    }


def expose_artist_sliders(tree, specs, *, panel_name="Artist Controls", modifier=None):
    """Expose typed artist-friendly sliders onto ``tree.interface`` and wire them to target sockets."""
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

        t_node = tree.nodes.get(sp.get("node", "")) if sp.get("node") else None
        t_sock = t_node.inputs.get(sp.get("socket", "")) if (t_node is not None and sp.get("socket")) else None
        out_sock = group_in.outputs.get(sname)
        if out_sock is not None and t_sock is not None:
            tree.links.new(out_sock, t_sock)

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
    ng.nodes.new("NodeGroupInput")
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
    def resolve_active_node_tree(context):
        """Return the active editable NodeTree from a Node Editor, active object, or scene."""
        space = getattr(context, "space_data", None)
        if space is not None and getattr(space, "type", "") == "NODE_EDITOR":
            tree = getattr(space, "edit_tree", None) or getattr(space, "node_tree", None)
            return tree if _layout.is_layoutable_tree(tree) else None
        obj = getattr(context, "active_object", None)
        if obj is not None:
            gn = next((m.node_group for m in obj.modifiers if m.type == "NODES" and m.node_group), None)
            if _layout.is_layoutable_tree(gn):
                return gn
            mat = getattr(obj, "active_material", None)
            if mat is not None and _layout.is_layoutable_tree(getattr(mat, "node_tree", None)):
                return mat.node_tree
            if obj.type == "LIGHT" and _layout.is_layoutable_tree(getattr(obj.data, "node_tree", None)):
                return obj.data.node_tree
        scene = getattr(context, "scene", None)
        if scene is not None:
            for comp in compositor_stack.groups(scene):
                if _layout.is_layoutable_tree(comp):
                    return comp
            world = getattr(scene, "world", None)
            if world is not None and _layout.is_layoutable_tree(getattr(world, "node_tree", None)):
                return world.node_tree
        return None


    class ANGELO_OT_node_graph_coauthor_tidy(bpy.types.Operator):
        bl_idname = "angelo.node_graph_coauthor_tidy"
        bl_label = "Tidy, Frame & Reroute Node Graph"
        bl_description = "Organize the active Shader, Geometry, Compositor, World, or Texture node graph left-to-right with semantic frames and reroutes"
        bl_options = {"REGISTER", "UNDO"}
        add_frames: BoolProperty(name="Semantic Frames", default=True)
        add_reroutes: BoolProperty(name="Bus Reroutes", default=True)

        @classmethod
        def poll(cls, context):
            return resolve_active_node_tree(context) is not None

        def invoke(self, context, event):
            wm = getattr(context, "window_manager", None)
            if wm is not None and not bpy.app.background:
                return wm.invoke_props_dialog(self)
            return self.execute(context)

        def execute(self, context):
            from .ui_text import rpt_
            tree = resolve_active_node_tree(context)
            if tree is None:
                self.report({"ERROR"}, rpt_("No active editable node tree found."))
                return {"CANCELLED"}
            rep = tidy_and_frame_node_tree(tree, add_frames=self.add_frames, add_reroutes=self.add_reroutes)
            self.report({"INFO"}, rpt_("Laid out {nodes} nodes ({frames} frames, {reroutes} reroutes).", nodes=rep["nodes_laid_out"], frames=rep["frames_added"], reroutes=rep["reroutes_added"]))
            return {"FINISHED"}

    COAUTHOR_CLASSES = (ANGELO_OT_node_graph_coauthor_tidy,)
else:
    COAUTHOR_CLASSES = ()
