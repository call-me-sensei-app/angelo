# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parallax Occlusion Mapping (POM) ShaderNodeGroup construction and link-preserving removal."""

import json

import bpy
import numpy as np

from . import color_spaces

POM_ORIG_VEC_PROP = "angelo_pom_orig_vector_link"


def _node_get_prop(node, key):
    if hasattr(node, "get") and hasattr(node, "__getitem__"):
        try:
            return node.get(key)
        except Exception:
            pass
    return getattr(node, f"_{key}", None)


def _node_set_prop(node, key, val):
    if hasattr(node, "__setitem__"):
        try:
            node[key] = val
            return
        except Exception:
            pass
    try:
        setattr(node, f"_{key}", val)
    except Exception:
        pass


def _node_pop_prop(node, key):
    if hasattr(node, "pop") and hasattr(node, "__contains__"):
        try:
            if key in node:
                node.pop(key, None)
            return
        except Exception:
            pass
    if hasattr(node, f"_{key}"):
        try:
            delattr(node, f"_{key}")
        except Exception:
            pass


def _output_socket_index(node, sock):
    for i, s in enumerate(getattr(node, "outputs", ())):
        if s == sock:
            return i
    return 0


def _resolve_output_socket(nt, spec_entry):
    if not isinstance(spec_entry, (list, tuple)) or len(spec_entry) < 2:
        return None
    src_name, sock_name = str(spec_entry[0]), str(spec_entry[1])
    if src_name in {"Angelo_POM", "Angelo_POM_Bump", "Angelo_POM_UV", "Angelo_POM_ShadowMix"}:
        return None
    src_node = nt.nodes.get(src_name)
    if src_node is None:
        return None
    if sock_name in src_node.outputs:
        return src_node.outputs[sock_name]
    if len(spec_entry) >= 3:
        idx = int(spec_entry[2])
        if 0 <= idx < len(src_node.outputs):
            return src_node.outputs[idx]
    return None


def record_pom_vector_link(nt, pom_node, tex_node):
    """Record ``tex_node.inputs['Vector']``'s original upstream link before wiring POM Displaced UV."""
    if tex_node is None or "Vector" not in getattr(tex_node, "inputs", ()):
        return
    vec_in = tex_node.inputs["Vector"]
    if not getattr(vec_in, "is_linked", False) or not getattr(vec_in, "links", None):
        return
    src_sock = vec_in.links[0].from_socket
    if src_sock.node == pom_node or getattr(src_sock.node, "name", "") == "Angelo_POM":
        return
    entry = [str(src_sock.node.name), str(src_sock.name), _output_socket_index(src_sock.node, src_sock)]
    _node_set_prop(tex_node, POM_ORIG_VEC_PROP, json.dumps(entry))
    raw_map = _node_get_prop(pom_node, POM_ORIG_VEC_PROP)
    saved_map = {}
    if isinstance(raw_map, str) and raw_map.startswith("{"):
        try:
            parsed = json.loads(raw_map)
            if isinstance(parsed, dict):
                saved_map = parsed
        except (ValueError, TypeError):
            saved_map = {}
    saved_map[str(tex_node.name)] = entry
    _node_set_prop(pom_node, POM_ORIG_VEC_PROP, json.dumps(saved_map))


def _track(context, block):
    if context is not None and hasattr(context, "track_id") and block is not None:
        context.track_id(block)
        if getattr(block, "node_tree", None) is not None:
            context.owned_ids.add(block.node_tree)
    return block


def _ensure_pom_height_image(name="Angelo_POM_Height", res=128, context=None):
    owned = getattr(context, "owned_ids", ()) if context is not None else ()
    is_staged = context is not None and hasattr(context, "track_id")
    img = bpy.data.images.get(name)
    if img is not None and (not is_staged or img in owned):
        return img
    img = _track(context, bpy.data.images.new(name, width=res, height=res, alpha=True, float_buffer=False))
    color_spaces.mark_stored(img.colorspace_settings)
    gy, gx = np.meshgrid(np.linspace(0, 1, res, dtype=np.float32), np.linspace(0, 1, res, dtype=np.float32), indexing="ij")
    u_brick = np.mod(gx * 4.0 + 0.5 * np.floor(gy * 4.0), 1.0)
    v_brick = np.mod(gy * 4.0, 1.0)
    du = np.minimum(u_brick, 1.0 - u_brick)
    dv = np.minimum(v_brick, 1.0 - v_brick)
    bevel = np.clip(np.minimum(du, dv) / 0.14, 0.0, 1.0)
    micro = 0.04 * np.sin(gx * 30.0) * np.cos(gy * 30.0)
    h = np.clip(0.15 + 0.80 * bevel + micro, 0.0, 1.0)
    rgba = np.ones((res, res, 4), dtype=np.float32)
    rgba[..., :3] = h[..., None]
    img.pixels.foreach_set(rgba.ravel())
    img.pack()
    return img


def _mnode(ng, op, a=None, b=None):
    n = ng.nodes.new("ShaderNodeMath")
    n.operation = op
    if a is not None:
        ng.links.new(a, n.inputs[0])
    if b is not None:
        ng.links.new(b, n.inputs[1])
    return n


def _vnode(ng, op, a=None, b=None):
    n = ng.nodes.new("ShaderNodeVectorMath")
    n.operation = op
    if a is not None:
        ng.links.new(a, n.inputs[0])
    if b is not None:
        ng.links.new(b, n.inputs[1])
    return n


def _build_pom_node_group(group_name, height_img, steps=12, self_shadow=True, uv_map="", context=None):
    owned = getattr(context, "owned_ids", ()) if context is not None else ()
    is_staged = context is not None and hasattr(context, "track_id")
    ng = bpy.data.node_groups.get(group_name)
    if is_staged:
        if ng is None or ng not in owned:
            ng = _track(context, bpy.data.node_groups.new(group_name, "ShaderNodeTree"))
    elif ng is None:
        ng = bpy.data.node_groups.new(group_name, "ShaderNodeTree")
    ng.nodes.clear()
    ng.interface.clear()
    ng.interface.new_socket(name="UV", in_out="INPUT", socket_type="NodeSocketVector")
    s_depth = ng.interface.new_socket(name="Depth Scale", in_out="INPUT", socket_type="NodeSocketFloat")
    s_depth.default_value = 0.04
    s_soft = ng.interface.new_socket(name="Shadow Softness", in_out="INPUT", socket_type="NodeSocketFloat")
    s_soft.default_value = 0.35
    ng.interface.new_socket(name="Displaced UV", in_out="OUTPUT", socket_type="NodeSocketVector")
    ng.interface.new_socket(name="Height", in_out="OUTPUT", socket_type="NodeSocketFloat")
    ng.interface.new_socket(name="Self Shadow", in_out="OUTPUT", socket_type="NodeSocketFloat")

    n_in, n_out = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
    n_geom, n_tang = ng.nodes.new("ShaderNodeNewGeometry"), ng.nodes.new("ShaderNodeTangent")
    n_tang.direction_type = "UV_MAP"
    if uv_map:
        n_tang.uv_map = uv_map

    n_bitan = _vnode(ng, "CROSS_PRODUCT", n_geom.outputs["Normal"], n_tang.outputs["Tangent"])
    vx = _vnode(ng, "DOT_PRODUCT", n_geom.outputs["Incoming"], n_tang.outputs["Tangent"]).outputs["Value"]
    vy = _vnode(ng, "DOT_PRODUCT", n_geom.outputs["Incoming"], n_bitan.outputs["Vector"]).outputs["Value"]
    vz_abs = _mnode(ng, "ABSOLUTE", _vnode(ng, "DOT_PRODUCT", n_geom.outputs["Incoming"], n_geom.outputs["Normal"]).outputs["Value"])
    n_vz = _mnode(ng, "MAXIMUM", vz_abs.outputs["Value"])
    n_vz.inputs[1].default_value = 0.15

    n_comb = ng.nodes.new("ShaderNodeCombineXYZ")
    ng.links.new(_mnode(ng, "DIVIDE", vx, n_vz.outputs["Value"]).outputs["Value"], n_comb.inputs["X"])
    ng.links.new(_mnode(ng, "DIVIDE", vy, n_vz.outputs["Value"]).outputs["Value"], n_comb.inputs["Y"])

    n_step_len = _mnode(ng, "DIVIDE", n_in.outputs["Depth Scale"])
    n_step_len.inputs[1].default_value = -float(steps)
    n_step_uv = ng.nodes.new("ShaderNodeVectorMath")
    n_step_uv.operation = "SCALE"
    ng.links.new(n_comb.outputs["Vector"], n_step_uv.inputs[0])
    ng.links.new(n_step_len.outputs["Value"], n_step_uv.inputs["Scale"])

    hit_flag, best_uv, best_h = None, n_in.outputs["UV"], None
    for i in range(int(steps)):
        layer_h = 1.0 - (i + 0.5) / float(steps)
        off = ng.nodes.new("ShaderNodeVectorMath")
        off.operation = "SCALE"
        ng.links.new(n_step_uv.outputs["Vector"], off.inputs[0])
        off.inputs["Scale"].default_value = float(i)
        pos = _vnode(ng, "ADD", n_in.outputs["UV"], off.outputs["Vector"])
        tex = ng.nodes.new("ShaderNodeTexImage")
        tex.image = height_img
        tex.extension = "REPEAT"
        ng.links.new(pos.outputs["Vector"], tex.inputs["Vector"])
        is_hit = _mnode(ng, "GREATER_THAN", tex.outputs["Color"])
        is_hit.inputs[1].default_value = layer_h
        if hit_flag is None:
            hit_flag, best_uv, best_h = is_hit.outputs["Value"], pos.outputs["Vector"], tex.outputs["Color"]
        else:
            need = _mnode(ng, "SUBTRACT", None, hit_flag)
            need.inputs[0].default_value = 1.0
            take = _mnode(ng, "MULTIPLY", need.outputs["Value"], is_hit.outputs["Value"])
            for dtype, cur_v, new_v, ia, ib, io, name_attr in (
                ("VECTOR", best_uv, pos.outputs["Vector"], 4, 5, 1, "uv"),
                ("FLOAT", best_h, tex.outputs["Color"], 2, 3, 0, "h"),
            ):
                mx = ng.nodes.new("ShaderNodeMix")
                mx.data_type = dtype
                ng.links.new(take.outputs["Value"], mx.inputs[0])
                ng.links.new(cur_v, mx.inputs[ia])
                ng.links.new(new_v, mx.inputs[ib])
                if name_attr == "uv":
                    best_uv = mx.outputs[io]
                else:
                    best_h = mx.outputs[io]
            hit_flag = _mnode(ng, "MAXIMUM", hit_flag, is_hit.outputs["Value"]).outputs["Value"]

    ng.links.new(best_uv, n_out.inputs["Displaced UV"])
    ng.links.new(best_h, n_out.inputs["Height"])
    if self_shadow:
        occ_max = None
        for k in (1, 2):
            l_off = ng.nodes.new("ShaderNodeVectorMath")
            l_off.operation = "SCALE"
            l_off.inputs[0].default_value = (0.45 * k / 2.0, 0.55 * k / 2.0, 0.0)
            ng.links.new(n_in.outputs["Depth Scale"], l_off.inputs["Scale"])
            l_pos = _vnode(ng, "ADD", best_uv, l_off.outputs["Vector"])
            l_tex = ng.nodes.new("ShaderNodeTexImage")
            l_tex.image = height_img
            ng.links.new(l_pos.outputs["Vector"], l_tex.inputs["Vector"])
            occ = _mnode(ng, "SUBTRACT", _mnode(ng, "SUBTRACT", l_tex.outputs["Color"], best_h).outputs["Value"])
            occ.inputs[1].default_value = 0.08 * k
            occ_max = occ.outputs["Value"] if occ_max is None else _mnode(ng, "MAXIMUM", occ_max, occ.outputs["Value"]).outputs["Value"]
        clamped = _mnode(ng, "MAXIMUM", occ_max)
        clamped.use_clamp = True
        clamped.inputs[1].default_value = 0.0
        neg_s = _mnode(ng, "MULTIPLY", n_in.outputs["Shadow Softness"])
        neg_s.inputs[1].default_value = -0.85
        sh = _mnode(ng, "MULTIPLY_ADD", clamped.outputs["Value"], neg_s.outputs["Value"])
        sh.use_clamp = True
        sh.inputs[2].default_value = 1.0
        ng.links.new(sh.outputs["Value"], n_out.inputs["Self Shadow"])
    else:
        n_out.inputs["Self Shadow"].default_value = 1.0
    return ng


def remove_pom_nodes(nt, bsdf):
    """Reconnect original upstream Base Color, Normal & UV links before removing Angelo POM helper nodes."""
    reconnected_bc = False
    reconnected_nrm = False
    pom_node = nt.nodes.get("Angelo_POM")
    bump_node = nt.nodes.get("Angelo_POM_Bump")
    uv_node = nt.nodes.get("Angelo_POM_UV")
    smx_node = nt.nodes.get("Angelo_POM_ShadowMix")

    if smx_node is not None and bsdf is not None and "Base Color" in bsdf.inputs:
        bc_in = bsdf.inputs["Base Color"]
        orig_bc = None
        if len(smx_node.inputs) > 6 and smx_node.inputs[6].is_linked:
            orig_bc = smx_node.inputs[6].links[0].from_socket
        if orig_bc is not None:
            for lk in list(bc_in.links):
                if lk.from_node == smx_node:
                    nt.links.remove(lk)
            nt.links.new(orig_bc, bc_in)
            reconnected_bc = True

    if bump_node is not None and bsdf is not None and "Normal" in bsdf.inputs:
        nrm_in = bsdf.inputs["Normal"]
        orig_nrm = None
        if "Normal" in bump_node.inputs and bump_node.inputs["Normal"].is_linked:
            orig_nrm = bump_node.inputs["Normal"].links[0].from_socket
        if orig_nrm is not None:
            for lk in list(nrm_in.links):
                if lk.from_node == bump_node:
                    nt.links.remove(lk)
            nt.links.new(orig_nrm, nrm_in)
            reconnected_nrm = True

    if pom_node is not None:
        orig_uv = None
        if "UV" in pom_node.inputs and pom_node.inputs["UV"].is_linked:
            src_uv = pom_node.inputs["UV"].links[0].from_socket
            if src_uv.node != uv_node:
                orig_uv = src_uv
        saved_map = {}
        raw_map = _node_get_prop(pom_node, POM_ORIG_VEC_PROP)
        if isinstance(raw_map, str) and raw_map.startswith("{"):
            try:
                parsed = json.loads(raw_map)
                if isinstance(parsed, dict):
                    saved_map = parsed
            except (ValueError, TypeError):
                saved_map = {}
        for n in list(nt.nodes):
            if n.type == "TEX_IMAGE" and "Vector" in n.inputs:
                vec_in = n.inputs["Vector"]
                was_pom_linked = vec_in.is_linked and any(lk.from_node == pom_node for lk in vec_in.links)
                if was_pom_linked:
                    for lk in list(vec_in.links):
                        if lk.from_node == pom_node:
                            nt.links.remove(lk)
                    entry = None
                    raw_n = _node_get_prop(n, POM_ORIG_VEC_PROP)
                    if isinstance(raw_n, str) and raw_n.startswith("["):
                        try:
                            entry = json.loads(raw_n)
                        except (ValueError, TypeError):
                            entry = None
                    if entry is None:
                        entry = saved_map.get(str(n.name))
                    restored_sock = _resolve_output_socket(nt, entry) if entry is not None else None
                    if restored_sock is not None:
                        nt.links.new(restored_sock, vec_in)
                    elif orig_uv is not None:
                        nt.links.new(orig_uv, vec_in)
                _node_pop_prop(n, POM_ORIG_VEC_PROP)

    for n in list(nt.nodes):
        if n.name in {"Angelo_POM", "Angelo_POM_Bump", "Angelo_POM_UV", "Angelo_POM_ShadowMix"}:
            nt.nodes.remove(n)
    return reconnected_bc, reconnected_nrm
