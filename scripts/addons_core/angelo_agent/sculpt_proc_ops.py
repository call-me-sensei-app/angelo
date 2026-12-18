# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-Destructive Sculpt Layers, Tileable Procedural Texture Graph, Safe AST GeoNodes Math & 3D Attribute Visualizers."""

import ast
import json
import math

import bpy
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .pbr_bake_maps import ensure_uv_map, save_image_data
from .proc_texture_graph_engine import evaluate_proc_texture_graph
from .refusal_codes import RefusalError
from .v27_world_spec import SCULPT_LAYERS_PROP
from . import mesh_buffers

ATTR_VIZ_MOD = "Angelo_AttrViz_Arrows"


def _load_sculpt(obj):
    raw = (obj.data.get(SCULPT_LAYERS_PROP) if obj.data else None) or obj.get(SCULPT_LAYERS_PROP)
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            d = json.loads(raw)
            if isinstance(d.get("layers"), list):
                return d
        except ValueError:
            pass
    return {"version": 1, "base_co": [], "layers": []}


def _save_sculpt(obj, data):
    raw = json.dumps(data)
    obj[SCULPT_LAYERS_PROP] = raw
    if obj.data is not None:
        obj.data[SCULPT_LAYERS_PROP] = raw


def _mesh_coords_normals(obj):
    n = len(obj.data.vertices)
    co = np.empty(n * 3, dtype=np.float32)
    no = np.empty(n * 3, dtype=np.float32)
    mesh_buffers.read_positions(obj.data, co)
    obj.data.vertices.foreach_get("normal", no)
    return co.reshape((n, 3)), no.reshape((n, 3))


def _laplacian_neighbor_mean(mesh, co):
    """Compute exact 1-ring vertex-neighbor average positions from mesh edges (fallback only if 0 edges)."""
    n = co.shape[0]
    if n == 0:
        return co.copy()
    edges = getattr(mesh, "edges", None)
    n_edges = len(edges) if edges is not None else 0
    if n_edges == 0:
        return np.broadcast_to(co.mean(axis=0)[None, :], co.shape).copy()
    if hasattr(edges, "foreach_get"):
        ev = np.empty(n_edges * 2, dtype=np.int32)
        edges.foreach_get("vertices", ev)
        ev = ev.reshape((n_edges, 2))
    else:
        pairs = [e.vertices if hasattr(e, "vertices") else e for e in edges]
        ev = np.array([(int(p[0]), int(p[1])) for p in pairs], dtype=np.int32).reshape((n_edges, 2))
    valid = (ev[:, 0] >= 0) & (ev[:, 0] < n) & (ev[:, 1] >= 0) & (ev[:, 1] < n) & (ev[:, 0] != ev[:, 1])
    ev = ev[valid]
    if len(ev) == 0:
        return np.broadcast_to(co.mean(axis=0)[None, :], co.shape).copy()
    u, v = ev[:, 0], ev[:, 1]
    nbr_sum = np.zeros_like(co, dtype=np.float32)
    deg = np.zeros(n, dtype=np.float32)
    np.add.at(nbr_sum, u, co[v])
    np.add.at(nbr_sum, v, co[u])
    np.add.at(deg, u, 1.0)
    np.add.at(deg, v, 1.0)
    out = co.copy()
    has_nbr = deg > 0.0
    out[has_nbr] = nbr_sum[has_nbr] / deg[has_nbr, None]
    return out


def _recompute_sculpt_mesh(obj, data):
    n = len(obj.data.vertices)
    base = np.array(data["base_co"], dtype=np.float32).reshape((n, 3))
    out = base.copy()
    layers = data["layers"]
    has_solo = any(l.get("solo") and not l.get("muted") for l in layers)
    for lay in layers:
        if lay.get("muted") or (has_solo and not lay.get("solo")):
            continue
        strength = float(lay.get("strength", 1.0)) * (-1.0 if lay.get("invert") else 1.0)
        deltas = np.array(lay["deltas"], dtype=np.float32).reshape((n, 3))
        mask = np.ones(n, dtype=np.float32)
        vg_name = lay.get("mask_vertex_group")
        if vg_name and vg_name in obj.vertex_groups:
            vg_i = obj.vertex_groups[vg_name].index
            mask = np.array([next((g.weight for g in v.groups if g.group == vg_i), 0.0) for v in obj.data.vertices], dtype=np.float32)
        out += deltas * (strength * mask[:, None])
    mesh_buffers.write_positions(obj.data, out.ravel())
    obj.data.update()
    return float(np.linalg.norm(out - base, axis=1).max()) if n else 0.0


def apply_sculpt_layer_ops(context, obj, operation):
    """Manage non-destructive strength/masked Sculpt Layers on ``obj``."""
    _mesh(context, obj)
    p, op = operation["parameters"], operation["parameters"]["operation"]
    co, no = _mesh_coords_normals(obj)
    n = co.shape[0]
    data = _load_sculpt(obj)
    if not data["base_co"] or len(data["base_co"]) != n * 3:
        data["base_co"] = np.round(co, 6).ravel().tolist()

    if op == "INIT_BASE":
        data["base_co"] = np.round(co, 6).ravel().tolist()
    elif op == "ADD_LAYER":
        lname = p.get("layer_name") or f"Sculpt_{len(data['layers']) + 1:02d}"
        data["layers"].append({
            "name": lname, "strength": float(p["strength"]), "muted": bool(p["muted"]),
            "solo": bool(p["solo"]), "invert": bool(p["invert"]),
            "mask_vertex_group": p.get("mask_vertex_group"), "deltas": [0.0] * (n * 3),
        })
    elif op == "STAMP_BRUSH":
        lname = p.get("layer_name") or "Sculpt_01"
        lay = next((l for l in data["layers"] if l["name"] == lname), None)
        if lay is None:
            lay = {"name": lname, "strength": float(p["strength"]), "muted": False, "solo": False,
                   "invert": False, "mask_vertex_group": p.get("mask_vertex_group"), "deltas": [0.0] * (n * 3)}
            data["layers"].append(lay)
        deltas = np.array(lay["deltas"], dtype=np.float32).reshape((n, 3))
        ctr, rad, bst = np.array(p["center"], dtype=np.float32), max(1e-4, float(p["radius"])), float(p["brush_strength"])
        fall = np.clip(1.0 - np.linalg.norm(co - ctr[None, :], axis=1) / rad, 0.0, 1.0)
        fall = fall * fall * (3.0 - 2.0 * fall)
        btype = p["brush_type"]
        if btype == "INFLATE":
            deltas += no * (fall * bst)[:, None]
        elif btype == "CREASE":
            deltas -= no * ((fall ** 2) * bst)[:, None]
        elif btype == "FLATTEN":
            plane_c = (co * fall[:, None]).sum(axis=0) / max(1e-6, float(fall.sum()))
            plane_n = (no * fall[:, None]).sum(axis=0)
            plane_n /= max(1e-6, float(np.linalg.norm(plane_n)))
            deltas -= plane_n[None, :] * (((co - plane_c[None, :]) @ plane_n) * fall * min(1.0, abs(bst)))[:, None]
        elif btype == "SMOOTH":
            nbr_mean = _laplacian_neighbor_mean(obj.data, co)
            deltas += (nbr_mean - co) * (fall * min(0.5, abs(bst)))[:, None]
        else:
            deltas[:, 2] += fall * bst
        lay["deltas"] = np.round(deltas, 6).ravel().tolist()
    elif op == "UPDATE_LAYER":
        for lay in data["layers"]:
            if lay["name"] == p["layer_name"]:
                lay.update({"strength": float(p["strength"]), "muted": bool(p["muted"]),
                            "solo": bool(p["solo"]), "invert": bool(p["invert"]),
                            "mask_vertex_group": p.get("mask_vertex_group")})
    elif op == "REMOVE_LAYER":
        data["layers"] = [l for l in data["layers"] if l["name"] != p["layer_name"]]

    max_d = _recompute_sculpt_mesh(obj, data)
    if op == "BAKE_TO_MESH":
        co_new, _ = _mesh_coords_normals(obj)
        data = {"version": 1, "base_co": np.round(co_new, 6).ravel().tolist(), "layers": []}
    _save_sculpt(obj, data)
    if hasattr(context, "extras") and operation.get("target"):
        context.extras.setdefault("v300_prop_syncs", []).append((operation["target"], SCULPT_LAYERS_PROP, json.dumps(data)))
    _update_stage(context)
    return _readback(obj, operation, sculpt_layers={"layer_count": len(data["layers"]), "max_disp": round(max_d, 5)})


def apply_proc_texture_graph(context, obj, operation):
    """Generate seamless tileable procedural PBR textures (Albedo/Height/Roughness/Normal) & shader graph."""
    _mesh(context, obj)
    ensure_uv_map(obj)
    p = operation["parameters"]
    pat, res, sc, det, seed = p["pattern"], int(p["resolution"]), float(p["scale"]), float(p["detail"]), int(p["seed"])
    nodes_spec = p.get("nodes") or []
    alb, h, rgh, nrm, ao, backend = evaluate_proc_texture_graph(
        nodes_spec, res=res, default_pattern=pat, scale=sc, detail=det, seed=seed,
    )
    seam_err = float(max(np.abs(h[:, 0] - np.roll(h, 1, axis=1)[:, 0]).mean(), np.abs(h[0, :] - np.roll(h, 1, axis=0)[0, :]).mean()))

    def _rgba(rgb):
        o = np.ones((res, res, 4), dtype=np.float32)
        o[..., :3] = rgb if rgb.ndim == 3 else rgb[..., None]
        return o

    mname = p.get("material_name") or f"Angelo_ProcTex_{pat}"
    owned = getattr(context, "owned_ids", ()) if context is not None else ()
    mat = bpy.data.materials.get(mname)
    if hasattr(context, "track_id"):
        if mat is None or mat not in owned:
            mat = context.track_id(bpy.data.materials.new(mname))
    elif mat is None:
        mat = bpy.data.materials.new(mname)
    if mat.node_tree is None:
        mat.use_nodes = True
    if hasattr(context, "owned_ids"):
        context.owned_ids.add(mat.node_tree)

    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    imgs = {}
    if p.get("bake_seamless_maps"):
        for k, data_arr, nc in (("ALBEDO", alb, False), ("HEIGHT", h, True), ("ROUGHNESS", rgh, True), ("AO", ao, True), ("NORMAL", nrm, True)):
            imgs[k] = save_image_data(f"{mname}_{k.title()}", _rgba(data_arr), non_color=nc, context=context)
        for key, sock, y in (("ALBEDO", "Base Color", 220), ("ROUGHNESS", "Roughness", 0), ("AO", None, -600), ("HEIGHT", None, -420)):
            tn = nt.nodes.new("ShaderNodeTexImage")
            tn.image, tn.location = imgs[key], (-440, y)
            if sock:
                nt.links.new(tn.outputs["Color"], bsdf.inputs[sock])
        tn_n, nm = nt.nodes.new("ShaderNodeTexImage"), nt.nodes.new("ShaderNodeNormalMap")
        tn_n.image, tn_n.location = imgs["NORMAL"], (-440, -220)
        nt.links.new(tn_n.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

    if not obj.data.materials:
        obj.data.materials.append(mat)
    else:
        obj.data.materials[0] = mat
    _update_stage(context)
    return _readback(obj, operation, proc_texture={
        "material": mat.name, "pattern": pat, "graph_nodes": len(nodes_spec), "resolution": res,
        "backend": backend, "seam_grad": round(seam_err, 5), "maps": {k: v.name for k, v in imgs.items()},
    })


_BIN_OPS = {ast.Add: "ADD", ast.Sub: "SUBTRACT", ast.Mult: "MULTIPLY", ast.Div: "DIVIDE", ast.Pow: "POWER", ast.Mod: "MODULO"}
_UNARY_FUNCS = {"sin": "SINE", "cos": "COSINE", "tan": "TANGENT", "abs": "ABSOLUTE", "sqrt": "SQRT", "exp": "EXPONENT"}
_BIN_FUNCS = {"min": "MINIMUM", "max": "MAXIMUM", "pow": "POWER"}


_FUNC_ARITY = {**{k: 1 for k in _UNARY_FUNCS}, **{k: 2 for k in _BIN_FUNCS}, "clamp": 3}


def validate_math_expression(expr):
    """Strictly parse and validate safe math AST (bounded size/depth/arity, finite numeric constants only)."""
    raw = str(expr or "").strip()
    if not raw or len(raw) > 512:
        raise RefusalError("Math expression must be 1..512 characters", code="VALIDATION")
    try:
        tree = ast.parse(raw, mode="eval")
    except SyntaxError as err:
        raise RefusalError(f"Invalid math expression: {err}", code="VALIDATION") from err
    allowed_vars = {"x", "y", "z", "index", "pi", "e"}
    count = 0

    def _walk(node, depth):
        nonlocal count
        count += 1
        if count > 128:
            raise RefusalError("Math expression exceeds 128 AST node limit", code="VALIDATION")
        if depth > 24:
            raise RefusalError("Math expression exceeds maximum nesting depth (24)", code="VALIDATION")
        if isinstance(node, ast.Expression):
            _walk(node.body, depth + 1)
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)) or not math.isfinite(float(node.value)):
                raise RefusalError("Math expression constants must be finite numbers", code="VALIDATION")
        elif isinstance(node, ast.Name):
            if node.id not in allowed_vars:
                raise RefusalError(f"Unsupported identifier in math expression: {node.id!r}", code="VALIDATION")
        elif isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, (ast.USub, ast.UAdd)):
                raise RefusalError(f"Unsupported unary operator: {type(node.op).__name__}", code="VALIDATION")
            _walk(node.operand, depth + 1)
        elif isinstance(node, ast.BinOp):
            if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod)):
                raise RefusalError(f"Unsupported binary operator: {type(node.op).__name__}", code="VALIDATION")
            _walk(node.left, depth + 1)
            _walk(node.right, depth + 1)
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _FUNC_ARITY or node.keywords:
                raise RefusalError("Unsupported function call or keyword argument in math expression", code="VALIDATION")
            want = _FUNC_ARITY[node.func.id]
            if len(node.args) != want:
                raise RefusalError(f"{node.func.id}() expects {want} argument(s), got {len(node.args)}", code="VALIDATION")
            for arg in node.args:
                _walk(arg, depth + 1)
        else:
            raise RefusalError(f"Unsupported syntax node in math expression: {type(node).__name__}", code="VALIDATION")

    _walk(tree, 0)
    return tree


def build_math_expr_geonodes(obj, p):
    """Compile a validated AST math expression into native Blender 5.3 Geometry Nodes math nodes."""
    tree = validate_math_expression(p["expression"])
    ng = bpy.data.node_groups.new(f"Angelo_Expr_{obj.name[:16]}", "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_in, n_out = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")

    n_pos = ng.nodes.new("GeometryNodeInputPosition")
    n_sep = ng.nodes.new("ShaderNodeSeparateXYZ")
    ng.links.new(n_pos.outputs["Position"], n_sep.inputs["Vector"])
    n_idx = ng.nodes.new("GeometryNodeInputIndex")

    def _const(val):
        n = ng.nodes.new("ShaderNodeValue")
        n.outputs[0].default_value = float(val)
        return n.outputs[0]

    def _emit(node):
        if isinstance(node, ast.Constant):
            return _const(float(node.value))
        if isinstance(node, ast.Name):
            if node.id in {"x", "y", "z"}:
                return n_sep.outputs[node.id.upper()]
            return n_idx.outputs["Index"] if node.id == "index" else _const(math.pi if node.id == "pi" else math.e)
        if isinstance(node, ast.UnaryOp):
            inner = _emit(node.operand)
            if isinstance(node.op, ast.USub):
                m = ng.nodes.new("ShaderNodeMath")
                m.operation = "MULTIPLY"
                ng.links.new(inner, m.inputs[0])
                m.inputs[1].default_value = -1.0
                return m.outputs["Value"]
            return inner
        if isinstance(node, ast.BinOp):
            m = ng.nodes.new("ShaderNodeMath")
            m.operation = _BIN_OPS[type(node.op)]
            ng.links.new(_emit(node.left), m.inputs[0])
            ng.links.new(_emit(node.right), m.inputs[1])
            return m.outputs["Value"]
        if isinstance(node, ast.Call):
            fn = node.func.id
            if fn in _UNARY_FUNCS:
                m = ng.nodes.new("ShaderNodeMath")
                m.operation = _UNARY_FUNCS[fn]
                ng.links.new(_emit(node.args[0]), m.inputs[0])
                return m.outputs["Value"]
            if fn in _BIN_FUNCS:
                m = ng.nodes.new("ShaderNodeMath")
                m.operation = _BIN_FUNCS[fn]
                ng.links.new(_emit(node.args[0]), m.inputs[0])
                ng.links.new(_emit(node.args[1]), m.inputs[1])
                return m.outputs["Value"]
            c = ng.nodes.new("ShaderNodeClamp")
            for idx_a, sock_n in enumerate(("Value", "Min", "Max")):
                ng.links.new(_emit(node.args[idx_a]), c.inputs[sock_n])
            return c.outputs["Result"]
        raise RefusalError("Unsupported math expression node", code="VALIDATION")

    val_sock = _emit(tree.body)
    target = p["output_target"]
    if target == "ATTRIBUTE":
        st = ng.nodes.new("GeometryNodeStoreNamedAttribute")
        st.data_type = "FLOAT"
        st.inputs["Name"].default_value = p["attribute_name"]
        ng.links.new(n_in.outputs["Geometry"], st.inputs["Geometry"])
        ng.links.new(val_sock, st.inputs["Value"])
        ng.links.new(st.outputs["Geometry"], n_out.inputs["Geometry"])
    else:
        sp = ng.nodes.new("GeometryNodeSetPosition")
        ng.links.new(n_in.outputs["Geometry"], sp.inputs["Geometry"])
        if target == "OFFSET_NORMAL":
            nn = ng.nodes.new("GeometryNodeInputNormal")
            vm = ng.nodes.new("ShaderNodeVectorMath")
            vm.operation = "SCALE"
            ng.links.new(nn.outputs["Normal"], vm.inputs[0])
            ng.links.new(val_sock, vm.inputs["Scale"])
            ng.links.new(vm.outputs["Vector"], sp.inputs["Offset"])
        else:
            cb = ng.nodes.new("ShaderNodeCombineXYZ")
            ng.links.new(val_sock, cb.inputs["Z"])
            ng.links.new(cb.outputs["Vector"], sp.inputs["Offset"])
        ng.links.new(sp.outputs["Geometry"], n_out.inputs["Geometry"])

    mname = p.get("modifier_name") or "Angelo_MathExpr"
    mod = obj.modifiers.get(mname) or obj.modifiers.new(mname, "NODES")
    mod.node_group = ng
    return mod, ng


def apply_geonodes_math_expr(context, obj, operation):
    """Validate and install compiled AST Math Expression Geometry Nodes modifier."""
    _mesh(context, obj)
    p = operation["parameters"]
    validate_math_expression(p["expression"])
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_geonodes_ops", []).append({
            "kind": "MATH_EXPR", "target": operation["target"], "params": dict(p),
        })
    else:
        build_math_expr_geonodes(obj, p)
    _update_stage(context)
    return _readback(obj, operation, math_expr={"expression": p["expression"], "output_target": p["output_target"]})


def _palette_rgb(t_arr, pal):
    t = np.clip(t_arr, 0.0, 1.0)
    if pal == "INFERNO":
        r, g, b = np.clip(1.6 * t, 0, 1), np.clip(1.8 * (t - 0.28), 0, 1), np.clip(0.55 * np.sin(t * math.pi) + 0.5 * (t ** 3), 0, 1)
    elif pal == "TURBO":
        r, g, b = np.clip(np.sin((t - 0.15) * math.pi * 1.15), 0, 1), np.clip(np.sin(t * math.pi), 0, 1), np.clip(np.cos(t * math.pi * 0.85), 0, 1)
    else:
        r, g, b = np.clip(0.26 + 0.72 * (t ** 1.5), 0, 1), np.clip(0.05 + 0.86 * t, 0, 1), np.clip(0.33 + 0.45 * np.sin(t * math.pi) - 0.25 * t, 0, 1)
    return np.stack([r, g, b, np.ones_like(t)], axis=-1)


def build_attr_arrows_geonodes(obj, aname, scale):
    ng = bpy.data.node_groups.new(f"Angelo_Arrows_{obj.name[:14]}", "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_in, n_out = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
    cone = ng.nodes.new("GeometryNodeMeshCone")
    cone.inputs["Vertices"].default_value, cone.inputs["Radius Bottom"].default_value, cone.inputs["Depth"].default_value = 6, float(scale) * 0.18, float(scale)
    n_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
    n_attr.data_type, n_attr.inputs["Name"].default_value = "FLOAT", str(aname)
    n_abs, n_len = ng.nodes.new("ShaderNodeMath"), ng.nodes.new("ShaderNodeMath")
    n_abs.operation, n_len.operation, n_len.inputs[1].default_value = "ABSOLUTE", "MAXIMUM", 0.25
    ng.links.new(n_attr.outputs["Attribute"], n_abs.inputs[0])
    ng.links.new(n_abs.outputs["Value"], n_len.inputs[0])
    n_comb = ng.nodes.new("ShaderNodeCombineXYZ")
    n_comb.inputs["X"].default_value, n_comb.inputs["Y"].default_value = 1.0, 1.0
    ng.links.new(n_len.outputs["Value"], n_comb.inputs["Z"])
    n_nrm, n_aln = ng.nodes.new("GeometryNodeInputNormal"), ng.nodes.new("FunctionNodeAlignEulerToVector")
    n_aln.axis = "Z"
    ng.links.new(n_nrm.outputs["Normal"], n_aln.inputs["Vector"])
    inst, jg = ng.nodes.new("GeometryNodeInstanceOnPoints"), ng.nodes.new("GeometryNodeJoinGeometry")
    ng.links.new(n_in.outputs["Geometry"], inst.inputs["Points"])
    ng.links.new(cone.outputs["Mesh"], inst.inputs["Instance"])
    ng.links.new(n_aln.outputs["Rotation"], inst.inputs["Rotation"])
    ng.links.new(n_comb.outputs["Vector"], inst.inputs["Scale"])
    ng.links.new(n_in.outputs["Geometry"], jg.inputs["Geometry"])
    ng.links.new(inst.outputs["Instances"], jg.inputs["Geometry"])
    ng.links.new(jg.outputs["Geometry"], n_out.inputs["Geometry"])
    mod = obj.modifiers.get(ATTR_VIZ_MOD) or obj.modifiers.new(ATTR_VIZ_MOD, "NODES")
    mod.node_group = ng
    return mod, ng


def apply_attribute_visualizer(context, obj, operation):
    """Build heatmap color attribute and/or 3D arrow glyph overlay for any mesh attribute."""
    _mesh(context, obj)
    p = operation["parameters"]
    aname = p["attribute_name"]
    if p.get("remove_overlay"):
        if ATTR_VIZ_MOD in obj.modifiers:
            obj.modifiers.remove(obj.modifiers[ATTR_VIZ_MOD])
        if "Angelo_Heatmap" in obj.data.color_attributes:
            obj.data.color_attributes.remove(obj.data.color_attributes["Angelo_Heatmap"])
        _update_stage(context)
        return _readback(obj, operation, attribute_viz={"removed": True})

    attr = obj.data.attributes.get(aname)
    n_v = len(obj.data.vertices)
    if attr is not None and attr.domain == "POINT" and attr.data_type == "FLOAT":
        vals = np.empty(n_v, dtype=np.float32)
        attr.data.foreach_get("value", vals)
    else:
        co, _ = _mesh_coords_normals(obj)
        vals = co[:, 2] if n_v else np.zeros(0, dtype=np.float32)
    vmin, vmax = (float(vals.min()), float(vals.max())) if n_v else (0.0, 1.0)
    norm_v = (vals - vmin) / max(1e-6, vmax - vmin)

    if p["mode"] in {"HEATMAP_COLOR", "BOTH"} and n_v:
        ca = obj.data.color_attributes.get("Angelo_Heatmap") or obj.data.color_attributes.new(
            name="Angelo_Heatmap", type="FLOAT_COLOR", domain="POINT"
        )
        ca.data.foreach_set("color", _palette_rgb(norm_v, p["palette"]).astype(np.float32).ravel())
    if p["mode"] in {"VECTOR_ARROWS", "BOTH"}:
        if hasattr(context, "track_id") and hasattr(context, "extras"):
            context.extras.setdefault("v300_geonodes_ops", []).append({
                "kind": "ATTR_ARROWS", "target": operation["target"],
                "params": {"attribute_name": aname, "arrow_scale": float(p["arrow_scale"])},
            })
        else:
            build_attr_arrows_geonodes(obj, aname, float(p["arrow_scale"]))
    _update_stage(context)
    return _readback(obj, operation, attribute_viz={
        "attribute": aname, "mode": p["mode"], "min": round(vmin, 4), "max": round(vmax, 4),
    })
