# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""NPR / EEVEE Shader-to-RGB / Blender 5.3 per-light & node-group IR extraction (NO_NUMPY_OK)."""

from __future__ import annotations

from .engine_link_material_spec import (
    COMPILED_NODE_TYPES,
    LIGHT_DEPENDENT_NODE_TYPES,
    MAX_GRAPH_DEPTH,
    NPR_SHADER_NODE_TYPES,
    OPAQUE_GROUP_PREFIXES,
    clean_float as _clean_float,
    clean_vec as _clean_vec,
)

_NPR_GROUP_PARAM_KEYS = (
    ("Base Color", "base_color", "color4", [0.8, 0.8, 0.8, 1.0]),
    ("Shadow Color", "shadow_color", "color4", [0.28, 0.24, 0.36, 1.0]),
    ("Shadow Floor", "shadow_floor", "float", 0.35),
    ("AO Factor", "ao_factor", "float", 1.0),
    ("Shadow Threshold", "shadow_threshold", "float", 0.55),
    ("Shadow Softness", "shadow_softness", "float", 0.03),
    ("Midtone Threshold", "midtone_threshold", "float", 0.78),
    ("Midtone Strength", "midtone_strength", "float", 0.0),
    ("Terminator Color", "terminator_color", "color4", [0.85, 0.36, 0.22, 1.0]),
    ("Terminator Width", "terminator_width", "float", 0.06),
    ("Terminator Strength", "terminator_strength", "float", 0.25),
    ("Cast Shadow Softness", "cast_shadow_softness", "float", 0.08),
    ("Cast Shadow Threshold", "cast_shadow_threshold", "float", 0.50),
    ("Cast Shadow Crispness", "cast_shadow_crispness", "float", 0.85),
    ("Specular Color", "specular_color", "color4", [1.0, 0.98, 0.95, 1.0]),
    ("Specular Strength", "specular_strength", "float", 0.12),
    ("Specular Roughness", "specular_roughness", "float", 0.35),
    ("Specular Threshold", "specular_threshold", "float", 0.60),
    ("Specular Softness", "specular_softness", "float", 0.05),
    ("Rim Color", "rim_color", "color4", [1.0, 0.96, 0.92, 1.0]),
    ("Rim Strength", "rim_strength", "float", 0.25),
    ("Rim Threshold", "rim_threshold", "float", 0.65),
    ("Rim Softness", "rim_softness", "float", 0.08),
    ("Rim Light Gating", "rim_light_gating", "float", 0.65),
)

_COMPILABLE_NPR_TYPES = COMPILED_NODE_TYPES | LIGHT_DEPENDENT_NODE_TYPES | NPR_SHADER_NODE_TYPES


def is_opaque_group(node) -> bool:
    """True for special Angelo node groups that must stay structured rather than inlined."""
    ng = getattr(node, "node_tree", None)
    gname = str(getattr(ng, "name", "") or "")
    nname = str(getattr(node, "name", "") or "")
    if ng is None or not getattr(ng, "nodes", None):
        return True
    if gname.startswith(OPAQUE_GROUP_PREFIXES) or nname.startswith(OPAQUE_GROUP_PREFIXES):
        return True
    return bool(hasattr(ng, "get") and ng.get("angelo_npr_stylized_group"))


def is_npr_stylized_group(node) -> bool:
    if getattr(node, "type", "") != "GROUP":
        return False
    ng = getattr(node, "node_tree", None)
    gname = str(getattr(ng, "name", "") or "")
    return gname.startswith("AngeloNPRStylized") or bool(ng is not None and hasattr(ng, "get") and ng.get("angelo_npr_stylized_group"))


def active_surface_node(node_tree):
    if node_tree is None:
        return None, None
    nodes = list(getattr(node_tree, "nodes", ()) or ())
    outputs = [n for n in nodes if getattr(n, "type", "") == "OUTPUT_MATERIAL"]
    active = next((n for n in outputs if getattr(n, "is_active_output", False)), outputs[0] if outputs else None)
    if active is None:
        return None, None
    surf = active.inputs.get("Surface") if hasattr(active.inputs, "get") else None
    if surf is None or not getattr(surf, "is_linked", False) or not getattr(surf, "links", ()):
        return active, None
    return active, surf.links[0].from_node


def _walk_upstream_raw(root, max_depth=MAX_GRAPH_DEPTH):
    out, seen, stack = [], set(), [(root, 0)]
    while stack:
        cur, d = stack.pop()
        if cur is None or id(cur) in seen or d > max_depth:
            continue
        seen.add(id(cur))
        out.append(cur)
        for inp in getattr(cur, "inputs", ()) or ():
            if getattr(inp, "is_linked", False) and getattr(inp, "links", ()):
                stack.append((inp.links[0].from_node, d + 1))
    return out


def _first_image_name(root_node, max_depth=10) -> str:
    for u_n in _walk_upstream_raw(root_node, max_depth):
        if getattr(u_n, "type", "") == "TEX_IMAGE" and getattr(u_n, "image", None) is not None:
            return str(getattr(u_n.image, "name", "") or "")
    return ""


def _sock_get(node, name):
    inps = getattr(node, "inputs", None)
    return inps.get(name) if hasattr(inps, "get") else None


def _sock_val(sock, kind, fallback):
    raw = getattr(sock, "default_value", None) if sock is not None else None
    if raw is None:
        return list(fallback) if isinstance(fallback, list) else fallback
    return _clean_vec(raw, 4, 1.0) if kind == "color4" else _clean_float(raw, fallback)


def _walk_sock_link(sock, walk_fn):
    if sock is None or not getattr(sock, "is_linked", False) or not getattr(sock, "links", ()):
        return None
    lnk = sock.links[0]
    res = walk_fn(lnk.from_node, str(getattr(lnk.from_socket, "name", "") or ""), 0)
    return [res[0], res[1]] if res and res[0] is not None else None


def inline_group_node(group_node, out_sock_name, walk_scoped_fn, depth, scope_stack, diagnostics):
    """Inline a non-opaque ``ShaderNodeGroup`` output socket; return ``(nid, sock)`` or ``None``."""
    if is_opaque_group(group_node):
        return None
    ng = getattr(group_node, "node_tree", None)
    active_trees = {t for t, _ in scope_stack}
    if ng is None or id(ng) in active_trees or depth > MAX_GRAPH_DEPTH:
        if ng is not None and id(ng) in active_trees:
            diagnostics.append({
                "severity": "warn",
                "code": "group_cycle",
                "message": f"Recursive ShaderNodeGroup '{getattr(ng, 'name', '')}' skipped during inlining.",
            })
        return None
    g_nodes = list(getattr(ng, "nodes", ()) or ())
    g_out = next((n for n in g_nodes if getattr(n, "type", "") == "GROUP_OUTPUT" and getattr(n, "is_active_output", True)), None)
    if g_out is None:
        g_out = next((n for n in g_nodes if getattr(n, "type", "") == "GROUP_OUTPUT"), None)
    if g_out is None:
        return None
    inps = list(getattr(g_out, "inputs", ()) or ())
    target_in = next((i for i in inps if str(getattr(i, "name", "")) == str(out_sock_name) and getattr(i, "is_linked", False)), None)
    if target_in is None:
        target_in = next((i for i in inps if getattr(i, "is_linked", False)), None)
    if target_in is None or not getattr(target_in, "links", ()):
        return None
    outer_inputs = {}
    for idx, inp in enumerate(getattr(group_node, "inputs", ()) or ()):
        iname = str(getattr(inp, "name", "") or f"in{idx}")
        outer_inputs.setdefault(iname, inp)
    lnk = target_in.links[0]
    next_stack = scope_stack + ((id(ng), outer_inputs),)
    return walk_scoped_fn(lnk.from_node, str(getattr(lnk.from_socket, "name", "") or "0"), depth + 1, next_stack)


def _extract_s2rgb_bsdf_info(s2rgb_node, walk_fn):
    """Describe the upstream BSDF feeding a ``SHADERTORGB`` node."""
    info = {
        "bsdf_type": "BSDF_DIFFUSE",
        "color_value": [1.0, 1.0, 1.0],
        "color_link": None,
        "roughness_value": 0.5,
        "roughness_link": None,
        "metallic_value": 0.0,
        "metallic_link": None,
        "normal_link": None,
        "specular_weight": 0.0,
        "toon_size": 0.5,
        "toon_smooth": 0.05,
        "toon_component": "DIFFUSE",
        "base_image": "",
    }
    s_in = _sock_get(s2rgb_node, "Shader")
    if s_in is None or not getattr(s_in, "is_linked", False) or not getattr(s_in, "links", ()):
        return info

    cur, visited, bsdf_node, has_glossy = s_in.links[0].from_node, set(), None, False
    while cur is not None and id(cur) not in visited:
        visited.add(id(cur))
        ct = getattr(cur, "type", "")
        if ct == "REROUTE" and getattr(cur, "inputs", None) and cur.inputs[0].is_linked:
            cur = cur.inputs[0].links[0].from_node
            continue
        if ct in {"BSDF_DIFFUSE", "BSDF_PRINCIPLED", "BSDF_GLOSSY", "BSDF_TOON"}:
            bsdf_node = cur
            break
        if ct in {"MIX_SHADER", "ADD_SHADER"}:
            cands = []
            for inp in getattr(cur, "inputs", ()) or ():
                if getattr(inp, "is_linked", False) and getattr(inp, "links", ()):
                    cn = inp.links[0].from_node
                    cnt = getattr(cn, "type", "")
                    if cnt == "BSDF_GLOSSY":
                        has_glossy = True
                    if cnt in {"BSDF_PRINCIPLED", "BSDF_DIFFUSE", "BSDF_TOON", "BSDF_GLOSSY"}:
                        cands.append(cn)
            if cands:
                prio = {"BSDF_PRINCIPLED": 0, "BSDF_DIFFUSE": 1, "BSDF_TOON": 2, "BSDF_GLOSSY": 3}
                bsdf_node = min(cands, key=lambda n: prio.get(getattr(n, "type", ""), 9))
            break
        break
    if bsdf_node is None:
        return info

    bt = getattr(bsdf_node, "type", "BSDF_DIFFUSE")
    info["bsdf_type"] = bt
    col_s = _sock_get(bsdf_node, "Base Color" if bt == "BSDF_PRINCIPLED" else "Color")
    if col_s is not None:
        lk = _walk_sock_link(col_s, walk_fn)
        if lk:
            info["color_link"] = lk
            info["base_image"] = _first_image_name(col_s.links[0].from_node)
        else:
            info["color_value"] = _clean_vec(getattr(col_s, "default_value", (1, 1, 1)), 3, 1.0)
    rgh_s = _sock_get(bsdf_node, "Roughness")
    if rgh_s is not None:
        lk = _walk_sock_link(rgh_s, walk_fn)
        if lk:
            info["roughness_link"] = lk
        else:
            info["roughness_value"] = _clean_float(getattr(rgh_s, "default_value", 0.5), 0.5)
    met_s = _sock_get(bsdf_node, "Metallic")
    if met_s is not None:
        lk = _walk_sock_link(met_s, walk_fn)
        if lk:
            info["metallic_link"] = lk
        else:
            info["metallic_value"] = _clean_float(getattr(met_s, "default_value", 0.0), 0.0)
    info["normal_link"] = _walk_sock_link(_sock_get(bsdf_node, "Normal"), walk_fn)

    if bt == "BSDF_GLOSSY":
        info["specular_weight"] = 1.0
    elif bt == "BSDF_PRINCIPLED":
        spec_s = _sock_get(bsdf_node, "Specular IOR Level")
        info["specular_weight"] = max(0.0, min(1.0, _sock_val(spec_s, "float", 0.5)))
    elif has_glossy:
        info["specular_weight"] = 0.5
    if bt == "BSDF_TOON":
        info["toon_component"] = str(getattr(bsdf_node, "component", "DIFFUSE")).upper()
        info["toon_size"] = _sock_val(_sock_get(bsdf_node, "Size"), "float", 0.5)
        info["toon_smooth"] = _sock_val(_sock_get(bsdf_node, "Smooth"), "float", 0.05)
        if info["toon_component"] == "GLOSSY":
            info["specular_weight"] = 1.0
    return info


def _collect_subgraph_types(nodes_map, root_id):
    found, stack, seen = set(), [root_id], set()
    while stack:
        nid = stack.pop()
        if nid in seen or nid not in nodes_map:
            continue
        seen.add(nid)
        nd = nodes_map[nid]
        found.add(nd["type"])
        for inp in nd["inputs"].values():
            if inp.get("link"):
                stack.append(inp["link"][0])
    return found


def _extract_emission_root(surf_node, walk_fn):
    """Unwrap ``EMISSION`` / ``ADD_SHADER`` / ``MIX_SHADER`` wrappers into color root + additive branches."""
    extra_add, cur, seen = [], surf_node, set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        ct = getattr(cur, "type", "")
        if ct == "REROUTE" and getattr(cur, "inputs", None) and cur.inputs[0].is_linked:
            cur = cur.inputs[0].links[0].from_node
            continue
        if ct == "EMISSION":
            col_in = _sock_get(cur, "Color")
            strength = _sock_val(_sock_get(cur, "Strength"), "float", 1.0)
            lk = _walk_sock_link(col_in, walk_fn)
            return (lk[0], lk[1], strength, extra_add) if lk else (None, "", strength, extra_add)
        if ct in {"ADD_SHADER", "MIX_SHADER"}:
            start_idx = 1 if ct == "MIX_SHADER" else 0
            branches = [
                inp.links[0].from_node for idx, inp in enumerate(getattr(cur, "inputs", ()) or ())
                if idx >= start_idx and getattr(inp, "is_linked", False) and getattr(inp, "links", ())
            ]
            if branches:
                prim = next((b for b in branches if any(getattr(x, "type", "") == "SHADERTORGB" for x in _walk_upstream_raw(b))), branches[0])
                if ct == "ADD_SHADER":
                    for b in branches:
                        if b is not prim:
                            r_id, r_sock, r_str, _ = _extract_emission_root(b, walk_fn)
                            if r_id is not None:
                                extra_add.append({"node": r_id, "output": r_sock, "strength": r_str})
                cur = prim
                continue
        break
    if cur is not None:
        outs = getattr(cur, "outputs", ()) or ()
        out_name = str(getattr(outs[0], "name", "") or "Color") if outs else "Color"
        res = walk_fn(cur, out_name, 0)
        if res and res[0] is not None:
            return res[0], res[1], 1.0, extra_add
    return None, "", 1.0, extra_add


def _extract_npr_group(npr_group, walk_fn, nodes_map, params, socket_fidelity):
    g_params, g_links, base_image = {}, {}, ""
    for sock_name, key, kind, default in _NPR_GROUP_PARAM_KEYS:
        sock = _sock_get(npr_group, sock_name)
        g_params[key] = _sock_val(sock, kind, default)
        lk = _walk_sock_link(sock, walk_fn)
        if lk:
            g_links[key] = lk
            if key == "base_color":
                base_image = _first_image_name(sock.links[0].from_node)
    normal_link = _walk_sock_link(_sock_get(npr_group, "Normal"), walk_fn)
    all_types = set()
    for pair in list(g_links.values()) + ([normal_link] if normal_link else []):
        all_types |= _collect_subgraph_types(nodes_map, pair[0])
    unsupported = sorted(t for t in all_types if t not in _COMPILABLE_NPR_TYPES)
    compilable = not unsupported
    socket_fidelity["surface"] = "compiled_light" if compilable else "light_dependent"
    params.setdefault("base_color", g_params["base_color"])
    return {
        "kind": "npr_light_group",
        "group_name": str(getattr(getattr(npr_group, "node_tree", None), "name", "AngeloNPRStylized")),
        "params": g_params,
        "links": g_links,
        "normal_link": normal_link,
        "base_image": base_image,
        "has_specular": float(g_params.get("specular_strength", 0.0)) > 1e-4,
        "has_rim": float(g_params.get("rim_strength", 0.0)) > 1e-4,
        "light_dependent_nodes": ["LIGHT_ACCUMULATION", "LIGHT_EVALUATION", "LIGHT_INFO", "SHADOW_RAYCAST"],
        "compilable": compilable,
        "unsupported_nodes": unsupported,
    }


def _extract_s2rgb_graph(surf_node, s2rgb_raw, bsdf, walk_fn, nodes_map, bindings, params, socket_fidelity, diagnostics):
    root_id, root_sock, emit_strength, extra_add, principled_socket = None, "", 1.0, [], None
    if bsdf is not None:
        for pk, b in bindings.items():
            if "SHADERTORGB" in _collect_subgraph_types(nodes_map, b["node"]):
                principled_socket, root_id, root_sock = pk, b["node"], b["output"]
                break
    if root_id is None:
        root_id, root_sock, emit_strength, extra_add = _extract_emission_root(surf_node, walk_fn)

    s2rgb_map, first_normal, first_img, has_spec = {}, None, "", False
    for nid, nd in list(nodes_map.items()):
        if nd.get("type") != "SHADERTORGB":
            continue
        raw_n = next((rn for rn in s2rgb_raw if getattr(rn, "name", "") == nd.get("name")), s2rgb_raw[0])
        binfo = _extract_s2rgb_bsdf_info(raw_n, walk_fn)
        s2rgb_map[nid] = binfo
        first_normal = first_normal or binfo.get("normal_link")
        first_img = first_img or binfo.get("base_image", "")
        has_spec = has_spec or (binfo.get("specular_weight", 0.0) > 1e-4)

    types_used = set()
    if root_id is not None:
        types_used |= _collect_subgraph_types(nodes_map, root_id)
    for ex in extra_add:
        types_used |= _collect_subgraph_types(nodes_map, ex["node"])
    for binfo in s2rgb_map.values():
        for k in ("color_link", "roughness_link", "metallic_link", "normal_link"):
            if binfo.get(k):
                types_used |= _collect_subgraph_types(nodes_map, binfo[k][0])
    unsupported = sorted(t for t in types_used if t not in _COMPILABLE_NPR_TYPES)
    compilable = root_id is not None and not unsupported
    ambient_col, lit_col = [0.18, 0.16, 0.24], [0.8, 0.8, 0.8, 1.0]
    for nd in nodes_map.values():
        if nd.get("type") == "VALTORGB":
            stops = sorted((nd.get("props") or {}).get("stops") or [], key=lambda s: s["pos"])
            if stops:
                ambient_col, lit_col = list(stops[0]["color"][:3]), list(stops[-1]["color"][:4])
                break
    params.setdefault("base_color", lit_col)
    if not first_img:
        for nd in nodes_map.values():
            if nd.get("type") == "TEX_IMAGE" and (nd.get("props") or {}).get("image_name"):
                first_img = nd["props"]["image_name"]
                break

    target_sock = principled_socket or "surface"
    socket_fidelity[target_sock] = "compiled_light" if compilable else "light_dependent"
    if not compilable and unsupported:
        diagnostics.append({
            "severity": "warn",
            "code": "npr_light_unsupported_nodes",
            "channel": target_sock,
            "message": f"Light-dependent ShaderToRGB graph mixes unsupported node(s) ({', '.join(unsupported)}); never routed to Cycles baking.",
        })
    return {
        "kind": "shader_to_rgb",
        "output_node": root_id,
        "output_socket": root_sock,
        "emission_strength": emit_strength,
        "extra_additive": extra_add,
        "principled_socket": principled_socket,
        "s2rgb_nodes": s2rgb_map,
        "normal_link": first_normal,
        "base_image": first_img,
        "ambient_color": ambient_col,
        "has_specular": has_spec,
        "has_rim": bool(types_used & {"FRESNEL", "LAYER_WEIGHT"}) or bool(extra_add),
        "light_dependent_nodes": sorted(types_used & LIGHT_DEPENDENT_NODE_TYPES) or ["SHADERTORGB"],
        "compilable": compilable,
        "unsupported_nodes": unsupported,
    }


def _extract_light_acc_or_toon(light_acc, toon_nodes, upstream, walk_fn, nodes_map, params, socket_fidelity):
    if light_acc is not None:
        dc_s = _sock_get(light_acc, "Diffuse Color")
        d_lk = _walk_sock_link(dc_s, walk_fn)
        g_lk = _walk_sock_link(_sock_get(light_acc, "Glossy Color"), walk_fn)
        t_lk = _walk_sock_link(_sock_get(light_acc, "Transmission Color"), walk_fn)
        base_col = _sock_val(dc_s, "color4", [0.8, 0.8, 0.8, 1.0])
        shadow_col = [base_col[0] * 0.35, base_col[1] * 0.32, base_col[2] * 0.45, 1.0]
        for em in (n for n in upstream if getattr(n, "type", "") == "EMISSION"):
            shadow_col = _sock_val(_sock_get(em, "Color"), "color4", shadow_col)
            break
        types_used = set()
        for lk in (d_lk, g_lk, t_lk):
            if lk:
                types_used |= _collect_subgraph_types(nodes_map, lk[0])
        unsupported = sorted(t for t in types_used if t not in _COMPILABLE_NPR_TYPES)
        compilable = not unsupported
        socket_fidelity["surface"] = "compiled_light" if compilable else "light_dependent"
        params.setdefault("base_color", base_col)
        return {
            "kind": "light_accumulation",
            "diffuse_link": d_lk,
            "glossy_link": g_lk,
            "transmission_link": t_lk,
            "base_color": base_col,
            "shadow_color": shadow_col,
            "base_image": _first_image_name(dc_s.links[0].from_node) if (dc_s and getattr(dc_s, "is_linked", False)) else "",
            "has_specular": g_lk is not None,
            "has_rim": bool(types_used & {"FRESNEL", "LAYER_WEIGHT"}),
            "light_dependent_nodes": sorted((types_used & LIGHT_DEPENDENT_NODE_TYPES) | {"LIGHT_ACCUMULATION"}),
            "compilable": compilable,
            "unsupported_nodes": unsupported,
        }

    diff_t = next((n for n in toon_nodes if str(getattr(n, "component", "DIFFUSE")).upper() == "DIFFUSE"), toon_nodes[0])
    gloss_t = next((n for n in toon_nodes if str(getattr(n, "component", "DIFFUSE")).upper() == "GLOSSY"), None)
    col_s = _sock_get(diff_t, "Color")
    base_col = _sock_val(col_s, "color4", [0.8, 0.8, 0.8, 1.0])
    base_link = _walk_sock_link(col_s, walk_fn)
    base_image = _first_image_name(col_s.links[0].from_node) if (col_s and getattr(col_s, "is_linked", False)) else ""
    shadow_col, shadow_str = [base_col[0] * 0.35, base_col[1] * 0.32, base_col[2] * 0.45, 1.0], 0.35
    for em in (n for n in upstream if getattr(n, "type", "") == "EMISSION"):
        shadow_col = _sock_val(_sock_get(em, "Color"), "color4", shadow_col)
        shadow_str = _sock_val(_sock_get(em, "Strength"), "float", 0.35)
        break
    types_used = _collect_subgraph_types(nodes_map, base_link[0]) if base_link else set()
    unsupported = sorted(t for t in types_used if t not in _COMPILABLE_NPR_TYPES)
    compilable = not unsupported
    socket_fidelity["surface"] = "compiled_light" if compilable else "light_dependent"
    params.setdefault("base_color", base_col)
    return {
        "kind": "bsdf_toon",
        "base_color": base_col,
        "base_link": base_link,
        "base_image": base_image,
        "shadow_color": shadow_col,
        "shadow_strength": shadow_str,
        "diffuse_size": _sock_val(_sock_get(diff_t, "Size"), "float", 0.5),
        "diffuse_smooth": _sock_val(_sock_get(diff_t, "Smooth"), "float", 0.05),
        "has_specular": gloss_t is not None,
        "glossy_color": _sock_val(_sock_get(gloss_t, "Color"), "color4", [1.0, 1.0, 1.0, 1.0]) if gloss_t else [1.0, 1.0, 1.0, 1.0],
        "glossy_size": _sock_val(_sock_get(gloss_t, "Size"), "float", 0.2) if gloss_t else 0.2,
        "glossy_smooth": _sock_val(_sock_get(gloss_t, "Smooth"), "float", 0.05) if gloss_t else 0.05,
        "has_rim": bool(types_used & {"FRESNEL", "LAYER_WEIGHT"}),
        "light_dependent_nodes": ["BSDF_TOON"],
        "compilable": compilable,
        "unsupported_nodes": unsupported,
    }


def extract_npr_ir(node_tree, bsdf, walk_fn, nodes_map, bindings, params, socket_fidelity, diagnostics):
    """Inspect active Material Output for EEVEE ``ShaderToRGB`` / Blender 5.3 NPR / ``BSDF_TOON`` graphs."""
    _out_n, surf_node = active_surface_node(node_tree)
    if surf_node is None:
        return None, ("pbr" if bsdf is not None else "empty"), ""
    surf_type = str(getattr(surf_node, "type", "") or "")
    upstream = _walk_upstream_raw(surf_node)
    npr_group = next((n for n in upstream if is_npr_stylized_group(n)), None)
    if npr_group is not None:
        return _extract_npr_group(npr_group, walk_fn, nodes_map, params, socket_fidelity), "npr_light", surf_type
    s2rgb_raw = [n for n in upstream if getattr(n, "type", "") == "SHADERTORGB"]
    if s2rgb_raw:
        return _extract_s2rgb_graph(surf_node, s2rgb_raw, bsdf, walk_fn, nodes_map, bindings, params, socket_fidelity, diagnostics), "npr_light", surf_type
    light_acc = next((n for n in upstream if getattr(n, "type", "") == "LIGHT_ACCUMULATION"), None)
    toon_nodes = [n for n in upstream if getattr(n, "type", "") == "BSDF_TOON"]
    if light_acc is not None or (toon_nodes and bsdf is None):
        return _extract_light_acc_or_toon(light_acc, toon_nodes, upstream, walk_fn, nodes_map, params, socket_fidelity), "npr_light", surf_type
    if bsdf is None:
        diagnostics.append({
            "severity": "warn",
            "code": "non_principled_surface",
            "channel": "surface",
            "message": f"Active Material Output feeds '{surf_type}' without a Principled BSDF or recognized NPR graph.",
        })
        return None, "non_principled", surf_type
    return None, "pbr", surf_type
