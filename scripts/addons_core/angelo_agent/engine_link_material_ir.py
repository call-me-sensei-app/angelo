# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Typed Cross-Engine Material IR, active-output graph extractor, and per-socket classifier (NO_NUMPY_OK).

Extracts a deterministic intermediate representation from Blender's active Material Output node tree
(with node-group inlining, POM detection, and OpenPBR metadata), classifies every BSDF input socket
independently into ``native | compiled | baked | approx | dropped``, and separates the structural
``topology_hash`` from live scalar/colour uniform values so slider drags never trigger shader
recompilation or overwrite linked shader sockets.
"""

import hashlib
import json

from .engine_link_material_npr import extract_npr_ir, inline_group_node, is_opaque_group
from .engine_link_material_spec import (  # noqa: F401
    BAKE_ONLY_NODE_TYPES,
    BSDF_SOCKETS,
    COMPILED_NODE_TYPES,
    GRAPH_SOCKETS,
    LIGHT_DEPENDENT_NODE_TYPES,
    MAX_GRAPH_DEPTH,
    NPR_SHADER_NODE_TYPES,
    VIEW_DEPENDENT_NODE_TYPES,
    clean_float as _clean_float,
    clean_vec as _clean_vec,
    linear_to_srgb,
    linear_to_srgb_channel,
    srgb_to_linear_channel,
)
from .openpbr_spec import OPENPBR_PROP, POM_GROUP_PREFIX


def material_uid(mat):
    """Stable per-session or deterministic material identifier for glTF extras and delta packets."""
    suid = getattr(mat, "session_uid", None)
    name = str(getattr(mat, "name", "") or "Material")
    lib = getattr(getattr(mat, "library", None), "filepath", "") or ""
    if suid is not None:
        return f"mat_{int(suid)}"
    digest = hashlib.blake2b(f"{lib}:{name}".encode("utf-8"), digest_size=6).hexdigest()
    return f"mat_{digest}"


def find_active_bsdf(node_tree):
    """Find the Principled BSDF feeding the active Material Output (never an orphaned first BSDF)."""
    if node_tree is None:
        return None
    nodes = list(getattr(node_tree, "nodes", ()) or ())
    outputs = [n for n in nodes if getattr(n, "type", "") == "OUTPUT_MATERIAL"]
    active = next((n for n in outputs if getattr(n, "is_active_output", False)), None)
    if active is None and outputs:
        active = outputs[0]
    if active is not None:
        surf = active.inputs.get("Surface") if hasattr(active.inputs, "get") else None
        if surf is not None and getattr(surf, "is_linked", False):
            seen = set()
            stack = [surf.links[0].from_node]
            while stack:
                cur = stack.pop()
                if cur is None or id(cur) in seen:
                    continue
                seen.add(id(cur))
                ctype = getattr(cur, "type", "")
                if ctype == "BSDF_PRINCIPLED":
                    return cur
                if ctype == "REROUTE" and getattr(cur, "inputs", None) and cur.inputs[0].is_linked:
                    stack.append(cur.inputs[0].links[0].from_node)
                elif ctype == "MIX_SHADER":
                    for idx in (1, 2):
                        if idx < len(cur.inputs) and cur.inputs[idx].is_linked:
                            stack.append(cur.inputs[idx].links[0].from_node)
                elif ctype == "ADD_SHADER":
                    for inp in cur.inputs:
                        if inp.is_linked:
                            stack.append(inp.links[0].from_node)
    # Fallback when Material Output is absent/unlinked (e.g. unit-test stubs with standalone BSDF).
    return next((n for n in nodes if getattr(n, "type", "") == "BSDF_PRINCIPLED"), None)


def _socket_value(sock):
    dv = getattr(sock, "default_value", None)
    if dv is None:
        return 0.0
    if isinstance(dv, bool):
        return bool(dv)
    if hasattr(dv, "__len__"):
        return [_clean_float(x, 0.0) for x in dv]
    return _clean_float(dv, 0.0)


def _node_props(node):
    ntype = getattr(node, "type", "")
    props = {}
    if ntype == "TEX_IMAGE":
        img = getattr(node, "image", None)
        cs = getattr(getattr(img, "colorspace_settings", None), "name", "sRGB") if img is not None else "sRGB"
        props["image_name"] = str(getattr(img, "name", "") or "") if img is not None else ""
        props["filepath"] = str(getattr(img, "filepath", "") or "") if img is not None else ""
        props["color_space"] = "data" if str(cs).lower() in {"non-color", "raw", "linear", "linear rec.709"} else "srgb"
        props["projection"] = str(getattr(node, "projection", "FLAT"))
        props["extension"] = str(getattr(node, "extension", "REPEAT"))
    elif ntype == "MATH":
        props["operation"] = str(getattr(node, "operation", "ADD"))
        props["use_clamp"] = bool(getattr(node, "use_clamp", False))
    elif ntype == "VECT_MATH":
        props["operation"] = str(getattr(node, "operation", "ADD"))
    elif ntype == "MIX":
        props["data_type"] = str(getattr(node, "data_type", "FLOAT"))
        props["blend_type"] = str(getattr(node, "blend_type", "MIX"))
        props["clamp_factor"] = bool(getattr(node, "clamp_factor", True))
        props["clamp_result"] = bool(getattr(node, "clamp_result", False))
    elif ntype == "MIX_RGB":
        props["blend_type"] = str(getattr(node, "blend_type", "MIX"))
        props["use_clamp"] = bool(getattr(node, "use_clamp", False))
    elif ntype == "MAP_RANGE":
        props["interpolation_type"] = str(getattr(node, "interpolation_type", "LINEAR"))
        props["clamp"] = bool(getattr(node, "clamp", True))
    elif ntype == "CLAMP":
        props["clamp_type"] = str(getattr(node, "clamp_type", "MINMAX"))
    elif ntype == "VALTORGB":
        ramp = getattr(node, "color_ramp", None)
        props["interpolation"] = str(getattr(ramp, "interpolation", "LINEAR")) if ramp else "LINEAR"
        elems = getattr(ramp, "elements", ()) if ramp else ()
        props["stops"] = [
            {"pos": _clean_float(getattr(e, "position", 0.0)), "color": _clean_vec(getattr(e, "color", (0, 0, 0, 1)), 4)}
            for e in elems
        ]
    elif ntype == "MAPPING":
        props["vector_type"] = str(getattr(node, "vector_type", "POINT"))
    elif ntype == "TEX_NOISE":
        props["noise_dimensions"] = str(getattr(node, "noise_dimensions", "3D"))
        props["noise_type"] = str(getattr(node, "noise_type", "FBM"))
        props["normalize"] = bool(getattr(node, "normalize", True))
    elif ntype == "TEX_VORONOI":
        props["voronoi_dimensions"] = str(getattr(node, "voronoi_dimensions", "3D"))
        props["feature"] = str(getattr(node, "feature", "F1"))
        props["distance"] = str(getattr(node, "distance", "EUCLIDEAN"))
    elif ntype == "TEX_WAVE":
        props["wave_type"] = str(getattr(node, "wave_type", "BANDS"))
        props["bands_direction"] = str(getattr(node, "bands_direction", "X"))
        props["wave_profile"] = str(getattr(node, "wave_profile", "SIN"))
    elif ntype == "NORMAL_MAP":
        props["space"] = str(getattr(node, "space", "TANGENT"))
        props["uv_map"] = str(getattr(node, "uv_map", ""))
    elif ntype == "BUMP":
        props["invert"] = bool(getattr(node, "invert", False))
    elif ntype == "UVMAP":
        props["uv_map"] = str(getattr(node, "uv_map", ""))
    elif ntype == "SEPARATE_COLOR" or ntype == "COMBINE_COLOR":
        props["mode"] = str(getattr(node, "mode", "RGB"))
    elif ntype == "VALUE":
        outs = getattr(node, "outputs", ())
        props["value"] = _clean_float(outs[0].default_value, 0.0) if outs else 0.0
    elif ntype == "RGB":
        outs = getattr(node, "outputs", ())
        props["color"] = _clean_vec(outs[0].default_value, 4, 1.0) if outs else [1.0, 1.0, 1.0, 1.0]
    elif ntype == "BSDF_TOON":
        props["component"] = str(getattr(node, "component", "DIFFUSE")).upper()
    elif ntype == "LIGHT_EVALUATION":
        props["mode"] = str(getattr(node, "mode", getattr(node, "component", "DIFFUSE"))).upper()
    elif ntype == "GROUP":
        ng = getattr(node, "node_tree", None)
        props["group_name"] = str(getattr(ng, "name", "") or "")
    return props


def _detect_pom(node_tree):
    """Detect Angelo ray-marched POM node group and extract height image + depth/steps."""
    if node_tree is None:
        return None
    for node in getattr(node_tree, "nodes", ()) or ():
        if getattr(node, "type", "") != "GROUP":
            continue
        ng = getattr(node, "node_tree", None)
        gname = str(getattr(ng, "name", "") or "")
        if not (gname.startswith(POM_GROUP_PREFIX) or getattr(node, "name", "") == "Angelo_POM"):
            continue
        depth = 0.04
        steps = 16
        height_img = ""
        for inp in getattr(node, "inputs", ()) or ():
            lname = str(getattr(inp, "name", "")).lower()
            if "height" in lname or "scale" in lname or "depth" in lname:
                depth = _clean_float(getattr(inp, "default_value", depth), depth)
            elif "step" in lname:
                steps = max(4, min(64, int(round(_clean_float(getattr(inp, "default_value", steps), steps)))))
        if ng is not None:
            for gn in getattr(ng, "nodes", ()) or ():
                if getattr(gn, "type", "") == "TEX_IMAGE" and getattr(gn, "image", None) is not None:
                    height_img = str(getattr(gn.image, "name", "") or "")
                    break
        return {"enabled": True, "height_image": height_img, "depth": depth, "steps": steps}
    return None


def _is_native_chain(nodes_map, node_id, target_key, seen=None):
    """True when the subgraph feeding ``target_key`` is directly representable by glTF 2.0 native PBR."""
    if seen is None:
        seen = set()
    if node_id in seen or node_id not in nodes_map:
        return False
    seen.add(node_id)
    nd = nodes_map[node_id]
    ntype = nd["type"]
    if ntype in {"VALUE", "RGB"}:
        return True
    if ntype == "TEX_IMAGE":
        vec = nd["inputs"].get("Vector")
        if not vec or not vec.get("link"):
            return True
        return _is_native_uv(nodes_map, vec["link"][0], set(seen))
    if ntype == "NORMAL_MAP" and target_key == "normal":
        col = nd["inputs"].get("Color")
        if col and col.get("link"):
            return _is_native_chain(nodes_map, col["link"][0], "normal_tex", set(seen))
        return True
    if ntype == "REROUTE":
        inp = next(iter(nd["inputs"].values()), None)
        return bool(inp and inp.get("link") and _is_native_chain(nodes_map, inp["link"][0], target_key, set(seen)))
    return False


def _is_native_uv(nodes_map, node_id, seen):
    if node_id in seen or node_id not in nodes_map:
        return False
    seen.add(node_id)
    nd = nodes_map[node_id]
    if nd["type"] in {"TEX_COORD", "UVMAP"}:
        return True
    if nd["type"] == "MAPPING":
        vec = nd["inputs"].get("Vector")
        return not vec or not vec.get("link") or _is_native_uv(nodes_map, vec["link"][0], seen)
    return False


def _collect_subgraph_types(nodes_map, root_id):
    found = set()
    stack = [root_id]
    seen = set()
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


def extract_material_ir(mat):
    """Extract typed cross-engine Material IR dict from a Blender Material (or duck-typed stub)."""
    name = str(getattr(mat, "name", "") or "Material")
    uid = material_uid(mat)
    nt = getattr(mat, "node_tree", None) if getattr(mat, "use_nodes", False) else None
    bsdf = find_active_bsdf(nt)
    openpbr_meta = None
    raw_meta = mat.get(OPENPBR_PROP) if hasattr(mat, "get") else None
    if isinstance(raw_meta, str) and raw_meta.strip():
        try:
            parsed = json.loads(raw_meta)
            if isinstance(parsed, dict):
                openpbr_meta = parsed
        except ValueError:
            pass

    params = {}
    linked_sockets = []
    if bsdf is not None:
        for key, (sock_name, kind, _cs) in BSDF_SOCKETS.items():
            sock = bsdf.inputs.get(sock_name) if hasattr(bsdf.inputs, "get") else None
            if sock is None:
                continue
            if getattr(sock, "is_linked", False):
                linked_sockets.append(key)
                continue   # NEVER emit default_value for a linked socket (P0 bug fix).
            raw = getattr(sock, "default_value", None)
            if kind == "color4":
                params[key] = _clean_vec(raw, 4, 1.0)
            elif kind == "bool":
                params[key] = bool(raw)
            else:
                params[key] = _clean_float(raw, 0.0)

    # Walk upstream shader graph from connected BSDF sockets.
    nodes_map = {}
    bindings = {}
    diagnostics = []
    id_counter = [0]
    node_to_id = {}

    def _walk_scoped(node, out_sock="", depth=0, scope_stack=()):
        if node is None:
            return None, out_sock
        if depth > MAX_GRAPH_DEPTH:
            diagnostics.append({"severity": "warn", "code": "depth_limit",
                                "message": f"Shader graph depth exceeded {MAX_GRAPH_DEPTH} at '{getattr(node, 'name', '')}'"})
            return None, out_sock
        ntype = getattr(node, "type", "UNKNOWN")
        if ntype == "REROUTE" and getattr(node, "inputs", None) and node.inputs[0].is_linked:
            lnk = node.inputs[0].links[0]
            return _walk_scoped(lnk.from_node, str(getattr(lnk.from_socket, "name", "") or out_sock), depth + 1, scope_stack)
        if ntype == "GROUP_INPUT" and scope_stack:
            outer_sock = scope_stack[-1][1].get(out_sock)
            if outer_sock is not None and getattr(outer_sock, "is_linked", False) and getattr(outer_sock, "links", ()):
                lnk = outer_sock.links[0]
                return _walk_scoped(lnk.from_node, str(getattr(lnk.from_socket, "name", "") or "0"), depth + 1, scope_stack[:-1])
            val = _socket_value(outer_sock) if outer_sock is not None else 0.0
            id_counter[0] += 1
            cid = f"n{id_counter[0]}"
            is_col = isinstance(val, list) and len(val) >= 3
            nodes_map[cid] = {
                "id": cid, "name": str(out_sock or cid), "type": "RGB" if is_col else "VALUE",
                "props": {"color": _clean_vec(val, 4, 1.0)} if is_col else {"value": _clean_float(val, 0.0)},
                "inputs": {},
            }
            return cid, ("Color" if is_col else "Value")
        if ntype == "GROUP" and not is_opaque_group(node):
            inlined = inline_group_node(node, out_sock, _walk_scoped, depth, scope_stack, diagnostics)
            if inlined is not None and inlined[0] is not None:
                return inlined
        key = (id(node), tuple(t for t, _ in scope_stack))
        if key in node_to_id:
            return node_to_id[key], out_sock
        id_counter[0] += 1
        nid = f"n{id_counter[0]}"
        node_to_id[key] = nid
        inps = {}
        for idx, inp in enumerate(getattr(node, "inputs", ()) or ()):
            iname = str(getattr(inp, "name", "") or f"in{idx}")
            slot_key = iname if iname not in inps else f"{iname}_{idx}"
            entry = {"index": idx, "value": _socket_value(inp), "link": None}
            if getattr(inp, "is_linked", False) and getattr(inp, "links", ()):
                lnk = inp.links[0]
                src_sock_raw = str(getattr(lnk.from_socket, "name", "") or "0")
                src_id, resolved_sock = _walk_scoped(lnk.from_node, src_sock_raw, depth + 1, scope_stack)
                if src_id is not None:
                    entry["link"] = [src_id, resolved_sock]
            inps[slot_key] = entry
        nodes_map[nid] = {
            "id": nid, "name": str(getattr(node, "name", nid)), "type": ntype,
            "props": _node_props(node), "inputs": inps,
        }
        return nid, out_sock

    if bsdf is not None:
        for port_key, sock_name, port_type in GRAPH_SOCKETS:
            sock = bsdf.inputs.get(sock_name) if hasattr(bsdf.inputs, "get") else None
            if sock is None or not getattr(sock, "is_linked", False) or not getattr(sock, "links", ()):
                continue
            lnk = sock.links[0]
            raw_out = str(getattr(lnk.from_socket, "name", "") or "")
            root_id, resolved_out = _walk_scoped(lnk.from_node, raw_out, 0, ())
            if root_id is not None:
                bindings[port_key] = {
                    "node": root_id,
                    "output": resolved_out,
                    "type": port_type,
                }

    pom = _detect_pom(nt)
    if pom is not None:
        params["pom_depth"] = pom["depth"]
        params["pom_steps"] = pom["steps"]

    # Classify every socket independently: native | compiled | baked | approx | dropped.
    socket_fidelity = {}
    bake_channels = []
    compile_channels = []
    for port_key, bind in bindings.items():
        if _is_native_chain(nodes_map, bind["node"], port_key):
            socket_fidelity[port_key] = "native"
            continue
        types_used = _collect_subgraph_types(nodes_map, bind["node"])
        has_light_dep = bool(types_used & LIGHT_DEPENDENT_NODE_TYPES)
        has_bake_only = bool(types_used & BAKE_ONLY_NODE_TYPES)
        unsupported = sorted(t for t in types_used if t not in COMPILED_NODE_TYPES and t not in BAKE_ONLY_NODE_TYPES)
        has_view_dep = bool(types_used & VIEW_DEPENDENT_NODE_TYPES)
        if has_light_dep:
            npr_unsup = sorted(t for t in types_used if t not in (COMPILED_NODE_TYPES | LIGHT_DEPENDENT_NODE_TYPES | NPR_SHADER_NODE_TYPES))
            socket_fidelity[port_key] = "compiled_light" if not npr_unsup else "light_dependent"
            if not npr_unsup:
                compile_channels.append(port_key)
        elif not has_bake_only and not unsupported:
            socket_fidelity[port_key] = "compiled"
            compile_channels.append(port_key)
        elif has_view_dep and (has_bake_only or unsupported):
            socket_fidelity[port_key] = "approx"
            diagnostics.append({
                "severity": "warn", "code": "view_dependent_unsupported", "channel": port_key,
                "message": f"Channel '{port_key}' mixes view-dependent and unsupported nodes ({', '.join(unsupported or sorted(types_used & BAKE_ONLY_NODE_TYPES))}); approximating instead of baking view dependence.",
            })
        else:
            socket_fidelity[port_key] = "baked"
            bake_channels.append(port_key)
            reasons = sorted((types_used & BAKE_ONLY_NODE_TYPES) | set(unsupported))
            diagnostics.append({
                "severity": "info", "code": "channel_requires_bake", "channel": port_key,
                "message": f"Channel '{port_key}' uses static/Cycles nodes ({', '.join(reasons)}); scheduled for selective texture baking.",
            })

    # Advanced OpenPBR lobes beyond glTF core.
    advanced_lobes = []
    if float(params.get("thin_film_thickness", 0.0) or 0.0) > 1e-4:
        advanced_lobes.append("thin_film")
    if float(params.get("sheen_weight", 0.0) or 0.0) > 1e-4 or "sheen_weight" in bindings:
        advanced_lobes.append("sheen")
    if float(params.get("subsurface_weight", 0.0) or 0.0) > 1e-4:
        advanced_lobes.append("subsurface")
    if float(params.get("specular_anisotropy", 0.0) or 0.0) > 1e-4:
        advanced_lobes.append("anisotropy")
    if float(params.get("transmission_weight", 0.0) or 0.0) > 1e-4:
        advanced_lobes.append("transmission")
    if float(params.get("coat_weight", 0.0) or 0.0) > 1e-4 or "coat_weight" in bindings:
        advanced_lobes.append("clearcoat")
    if pom is not None:
        advanced_lobes.append("pom")

    npr_ir, surface_mode, surface_node_type = extract_npr_ir(
        nt, bsdf, lambda n, osock="", d=0: _walk_scoped(n, osock, d, ()),
        nodes_map, bindings, params, socket_fidelity, diagnostics,
    )
    if npr_ir is not None and npr_ir.get("compilable") and "surface" not in compile_channels:
        compile_channels.append("surface")

    # Topology hash: excludes scalar/color leaf default values so slider drags keep the same hash.
    topo_payload = {
        "has_bsdf": bsdf is not None,
        "surface_mode": surface_mode,
        "npr_kind": npr_ir["kind"] if npr_ir else "",
        "linked": sorted(linked_sockets),
        "bindings": {k: (v["node"], v["output"], v["type"]) for k, v in sorted(bindings.items())},
        "nodes": {
            nid: {
                "type": nd["type"],
                "struct_props": {k: v for k, v in nd["props"].items() if k not in {"value", "color", "stops"}},
                "stop_count": len(nd["props"].get("stops", ())),
                "links": {ik: iv["link"] for ik, iv in sorted(nd["inputs"].items()) if iv.get("link")},
            }
            for nid, nd in sorted(nodes_map.items())
        },
        "advanced_lobes": sorted(advanced_lobes),
        "pom": bool(pom),
    }
    topology_hash = hashlib.blake2b(
        json.dumps(topo_payload, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        digest_size=12,
    ).hexdigest()

    overall_fidelity = "exact"
    if any(v == "dropped" for v in socket_fidelity.values()):
        overall_fidelity = "dropped"
    elif any(v in {"approx", "light_dependent"} for v in socket_fidelity.values()):
        overall_fidelity = "approx"
    elif bake_channels:
        overall_fidelity = "baked"

    return {
        "uid": uid,
        "name": name,
        "topology_hash": topology_hash,
        "color_space": "linear",
        "has_bsdf": bsdf is not None,
        "has_surface": bsdf is not None or npr_ir is not None,
        "surface_mode": surface_mode,
        "surface_node_type": surface_node_type,
        "npr": npr_ir,
        "parameters": params,
        "linked_sockets": sorted(linked_sockets),
        "nodes": nodes_map,
        "bindings": bindings,
        "pom": pom,
        "openpbr_meta": openpbr_meta,
        "advanced_lobes": advanced_lobes,
        "socket_fidelity": socket_fidelity,
        "compile_channels": sorted(compile_channels),
        "bake_channels": sorted(bake_channels),
        "fidelity": overall_fidelity,
        "diagnostics": diagnostics,
    }


def needs_custom_shader(ir, engine="godot"):
    """True when ``ir`` benefits from a generated spatial/template shader on ``engine``."""
    eng = str(engine or "godot").lower()
    if ir.get("npr") is not None:
        return True
    if ir.get("compile_channels"):
        return True
    lobes = set(ir.get("advanced_lobes") or ())
    if eng == "godot":
        return bool(lobes & {"thin_film", "sheen", "pom"})
    if eng == "unity":
        return bool(lobes & {"thin_film", "pom"})
    return False
