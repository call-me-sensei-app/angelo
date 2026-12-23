# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MaterialX v1.39 extended nodegraph exporter and optional PyMaterialXCore SDK validator (NO_NUMPY_OK).

Fixes the legacy ``TEX_NOISE`` Scale-to-amplitude bug by scaling 3D texture coordinates properly
before ``fractal3d`` / ``worleynoise3d``, expands support across core Blender math/color/ramp/bump
nodes, emits explicit diagnostics instead of silent ``constant(0.5)`` fallbacks, and validates the
resulting document with bundled ``MaterialX`` (PyMaterialXCore) whenever available.
"""

import xml.etree.ElementTree as ET

from .engine_link_material_ir import find_active_bsdf
from .refusal_codes import RefusalError

MTLX_PORT_MAP = {
    "Base Color": ("base_color", "color3"),
    "Roughness": ("specular_roughness", "float"),
    "Metallic": ("base_metalness", "float"),
    "Coat Weight": ("coat_weight", "float"),
    "Coat Roughness": ("coat_roughness", "float"),
    "Emission Color": ("emission_color", "color3"),
    "Emission Strength": ("emission_luminance", "float"),
    "Alpha": ("geometry_opacity", "float"),
    "Normal": ("geometry_normal", "vector3"),
}

_MATH_TO_MTLX = {
    "ADD": "add", "SUBTRACT": "subtract", "MULTIPLY": "multiply", "DIVIDE": "divide",
    "POWER": "power", "SQRT": "sqrt", "ABSOLUTE": "absval", "MINIMUM": "min",
    "MAXIMUM": "max", "MODULO": "modulo", "SINE": "sin", "COSINE": "cos",
}


def _safe_id(name, fallback="N"):
    cleaned = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in str(name or fallback))
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"N_{cleaned}"
    return cleaned


def _fmt_f(val):
    return f"{float(val):.6f}"


def _fmt_c3(val):
    c = list(val)[:3] if hasattr(val, "__len__") else [val, val, val]
    while len(c) < 3:
        c.append(c[-1] if c else 0.0)
    return f"{float(c[0]):.6f}, {float(c[1]):.6f}, {float(c[2]):.6f}"


def _input_val(node, name, default):
    inps = getattr(node, "inputs", None)
    sock = inps.get(name) if hasattr(inps, "get") else None
    if sock is None:
        return default
    return getattr(sock, "default_value", default)


def export_shader_nodegraph(root, mat_id, node_tree, *, diagnostics=None):
    """Serialize connected Blender shader nodes into a MaterialX v1.39 ``<nodegraph>``."""
    diags = diagnostics if diagnostics is not None else []
    if node_tree is None:
        return None, {}
    bsdf = find_active_bsdf(node_tree)
    if bsdf is None:
        return None, {}
    ng_name = f"{mat_id}_NG"
    ng_el = None
    bound_ports = {}
    exported = {}
    visiting = set()

    def _wire_or_value(parent_el, port_name, mtype, sock, default_val, depth):
        if sock is not None and getattr(sock, "is_linked", False) and getattr(sock, "links", ()):
            src_id, _ = _emit(sock.links[0].from_node, depth + 1)
            ET.SubElement(parent_el, "input", {"name": port_name, "type": mtype, "nodename": src_id})
        else:
            val = getattr(sock, "default_value", default_val) if sock is not None else default_val
            fmt = _fmt_c3(val) if mtype in {"color3", "vector3"} else _fmt_f(val[0] if hasattr(val, "__len__") else val)
            ET.SubElement(parent_el, "input", {"name": port_name, "type": mtype, "value": fmt})

    def _emit(node, depth=0):
        if node.name in exported:
            return exported[node.name]
        if node.name in visiting or depth > 64:
            raise RefusalError(f"MaterialX export detected cyclic or over-deep shader graph at '{node.name}'", code="VALIDATION")
        visiting.add(node.name)
        try:
            return _emit_body(node, depth)
        finally:
            visiting.discard(node.name)

    def _emit_body(node, depth):
        ntype = getattr(node, "type", "")
        if ntype == "REROUTE" and getattr(node, "inputs", None) and node.inputs[0].is_linked:
            res = _emit(node.inputs[0].links[0].from_node, depth + 1)
            exported[node.name] = res
            return res
        nid = _safe_id(node.name, "N")
        if ntype == "TEX_IMAGE" and getattr(node, "image", None) is not None:
            el = ET.SubElement(ng_el, "image", {"name": nid, "type": "color3"})
            fp = getattr(node.image, "filepath", "") or node.image.name
            ET.SubElement(el, "input", {"name": "file", "type": "filename", "value": str(fp)})
            res = (nid, "color3")
        elif ntype == "TEX_NOISE":
            # Fix legacy bug: scale texture coordinates by Scale; keep fractal3d amplitude at 1.0!
            sc = float(_input_val(node, "Scale", 5.0))
            det = max(1, int(round(float(_input_val(node, "Detail", 3.0)))))
            rgh = float(_input_val(node, "Roughness", 0.5))
            pos_id = f"{nid}_pos"
            tc_id = f"{nid}_tc"
            ET.SubElement(ng_el, "position", {"name": tc_id, "type": "vector3"})
            mul = ET.SubElement(ng_el, "multiply", {"name": pos_id, "type": "vector3"})
            vec_sock = node.inputs.get("Vector") if hasattr(node.inputs, "get") else None
            if vec_sock is not None and vec_sock.is_linked:
                src_v, _ = _emit(vec_sock.links[0].from_node, depth + 1)
                ET.SubElement(mul, "input", {"name": "in1", "type": "vector3", "nodename": src_v})
            else:
                ET.SubElement(mul, "input", {"name": "in1", "type": "vector3", "nodename": tc_id})
            ET.SubElement(mul, "input", {"name": "in2", "type": "float", "value": _fmt_f(sc)})
            el = ET.SubElement(ng_el, "fractal3d", {"name": nid, "type": "float"})
            ET.SubElement(el, "input", {"name": "position", "type": "vector3", "nodename": pos_id})
            ET.SubElement(el, "input", {"name": "amplitude", "type": "float", "value": "1.000000"})
            ET.SubElement(el, "input", {"name": "octaves", "type": "integer", "value": str(det)})
            ET.SubElement(el, "input", {"name": "diminish", "type": "float", "value": _fmt_f(max(0.05, min(0.95, rgh)))})
            res = (nid, "float")
        elif ntype == "TEX_VORONOI":
            sc = float(_input_val(node, "Scale", 5.0))
            rnd = float(_input_val(node, "Randomness", 1.0))
            pos_id, tc_id = f"{nid}_pos", f"{nid}_tc"
            ET.SubElement(ng_el, "position", {"name": tc_id, "type": "vector3"})
            mul = ET.SubElement(ng_el, "multiply", {"name": pos_id, "type": "vector3"})
            ET.SubElement(mul, "input", {"name": "in1", "type": "vector3", "nodename": tc_id})
            ET.SubElement(mul, "input", {"name": "in2", "type": "float", "value": _fmt_f(sc)})
            el = ET.SubElement(ng_el, "worleynoise3d", {"name": nid, "type": "float"})
            ET.SubElement(el, "input", {"name": "position", "type": "vector3", "nodename": pos_id})
            ET.SubElement(el, "input", {"name": "jitter", "type": "float", "value": _fmt_f(max(0.0, min(1.0, rnd)))})
            res = (nid, "float")
        elif ntype in {"MIX", "MIX_RGB"}:
            dtype = "RGBA" if ntype == "MIX_RGB" else getattr(node, "data_type", "FLOAT")
            mtype = "color3" if dtype == "RGBA" else ("vector3" if dtype == "VECTOR" else "float")
            el = ET.SubElement(ng_el, "mix", {"name": nid, "type": mtype})
            _wire_or_value(el, "mix", "float", node.inputs[0] if len(node.inputs) > 0 else None, 0.5, depth)
            ia, ib = ((1, 2) if ntype == "MIX_RGB" else ((6, 7) if dtype == "RGBA" else ((4, 5) if dtype == "VECTOR" else (2, 3))))
            _wire_or_value(el, "bg", mtype, node.inputs[ia] if ia < len(node.inputs) else None, [0.5, 0.5, 0.5] if mtype != "float" else 0.0, depth)
            _wire_or_value(el, "fg", mtype, node.inputs[ib] if ib < len(node.inputs) else None, [0.5, 0.5, 0.5] if mtype != "float" else 1.0, depth)
            res = (nid, mtype)
        elif ntype == "MATH":
            op = _MATH_TO_MTLX.get(getattr(node, "operation", "ADD"), "add")
            el = ET.SubElement(ng_el, op, {"name": nid, "type": "float"})
            _wire_or_value(el, "in1", "float", node.inputs[0] if len(node.inputs) > 0 else None, 0.5, depth)
            if op not in {"sqrt", "absval", "sin", "cos"}:
                _wire_or_value(el, "in2", "float", node.inputs[1] if len(node.inputs) > 1 else None, 0.5, depth)
            res = (nid, "float")
        elif ntype == "MAP_RANGE":
            el = ET.SubElement(ng_el, "remap", {"name": nid, "type": "float"})
            for idx, mname, fb in ((0, "in", 0.5), (1, "inlow", 0.0), (2, "inhigh", 1.0), (3, "outlow", 0.0), (4, "outhigh", 1.0)):
                _wire_or_value(el, mname, "float", node.inputs[idx] if idx < len(node.inputs) else None, fb, depth)
            res = (nid, "float")
        elif ntype == "CLAMP":
            el = ET.SubElement(ng_el, "clamp", {"name": nid, "type": "float"})
            for idx, mname, fb in ((0, "in", 0.5), (1, "low", 0.0), (2, "high", 1.0)):
                _wire_or_value(el, mname, "float", node.inputs[idx] if idx < len(node.inputs) else None, fb, depth)
            res = (nid, "float")
        elif ntype == "VALTORGB":
            ramp = getattr(node, "color_ramp", None)
            elems = list(getattr(ramp, "elements", ())) if ramp else []
            c0 = elems[0].color if elems else (0.0, 0.0, 0.0, 1.0)
            c1 = elems[-1].color if elems else (1.0, 1.0, 1.0, 1.0)
            el = ET.SubElement(ng_el, "mix", {"name": nid, "type": "color3"})
            _wire_or_value(el, "mix", "float", node.inputs[0] if len(node.inputs) > 0 else None, 0.5, depth)
            ET.SubElement(el, "input", {"name": "bg", "type": "color3", "value": _fmt_c3(c0)})
            ET.SubElement(el, "input", {"name": "fg", "type": "color3", "value": _fmt_c3(c1)})
            if len(elems) > 2:
                diags.append({"severity": "info", "code": "mtlx_ramp_endpoints", "node": node.name,
                              "message": f"ColorRamp '{node.name}' has {len(elems)} stops; MaterialX export approximates endpoints (use compiled shader or auto-bake for multi-stop precision)."})
            res = (nid, "color3")
        elif ntype == "INVERT":
            el = ET.SubElement(ng_el, "invert", {"name": nid, "type": "color3"})
            _wire_or_value(el, "in", "color3", node.inputs[1] if len(node.inputs) > 1 else None, [0.5, 0.5, 0.5], depth)
            _wire_or_value(el, "amount", "float", node.inputs[0] if len(node.inputs) > 0 else None, 1.0, depth)
            res = (nid, "color3")
        elif ntype == "NORMAL_MAP":
            el = ET.SubElement(ng_el, "normalmap", {"name": nid, "type": "vector3"})
            _wire_or_value(el, "scale", "float", node.inputs.get("Strength") if hasattr(node.inputs, "get") else None, 1.0, depth)
            col_s = node.inputs.get("Color") if hasattr(node.inputs, "get") else None
            if col_s is not None and col_s.is_linked:
                src_id, _ = _emit(col_s.links[0].from_node, depth + 1)
                ET.SubElement(el, "input", {"name": "in", "type": "vector3", "nodename": src_id})
            res = (nid, "vector3")
        elif ntype == "BUMP":
            el = ET.SubElement(ng_el, "bump", {"name": nid, "type": "vector3"})
            _wire_or_value(el, "height", "float", node.inputs.get("Height") if hasattr(node.inputs, "get") else None, 0.5, depth)
            _wire_or_value(el, "scale", "float", node.inputs.get("Strength") if hasattr(node.inputs, "get") else None, 1.0, depth)
            res = (nid, "vector3")
        elif ntype == "VALUE":
            val = float(node.outputs[0].default_value) if getattr(node, "outputs", ()) else 0.0
            el = ET.SubElement(ng_el, "constant", {"name": nid, "type": "float"})
            ET.SubElement(el, "input", {"name": "value", "type": "float", "value": _fmt_f(val)})
            res = (nid, "float")
        elif ntype == "RGB":
            col = node.outputs[0].default_value if getattr(node, "outputs", ()) else (1.0, 1.0, 1.0, 1.0)
            el = ET.SubElement(ng_el, "constant", {"name": nid, "type": "color3"})
            ET.SubElement(el, "input", {"name": "value", "type": "color3", "value": _fmt_c3(col)})
            res = (nid, "color3")
        else:
            diags.append({"severity": "warn", "code": "mtlx_unsupported_node", "node": node.name, "node_type": ntype,
                          "message": f"Shader node '{node.name}' ({ntype}) has no exact MaterialX 1.39 mapping; emitted fallback constant and flagged for baking."})
            el = ET.SubElement(ng_el, "constant", {"name": nid, "type": "float"})
            ET.SubElement(el, "input", {"name": "value", "type": "float", "value": "0.500000"})
            res = (nid, "float")
        exported[node.name] = res
        return res

    for b_sock, (m_port, m_type) in MTLX_PORT_MAP.items():
        sock = bsdf.inputs.get(b_sock) if hasattr(bsdf.inputs, "get") else None
        if sock is None or not getattr(sock, "is_linked", False) or not getattr(sock, "links", ()):
            continue
        if ng_el is None:
            ng_el = ET.SubElement(root, "nodegraph", {"name": ng_name})
        src_id, _ = _emit(sock.links[0].from_node, 0)
        out_name = f"out_{m_port}"
        ET.SubElement(ng_el, "output", {"name": out_name, "type": m_type, "nodename": src_id})
        bound_ports[m_port] = (ng_name, out_name, m_type)
    return ng_name if ng_el is not None else None, bound_ports


def validate_mtlx_with_sdk(xml_text):
    """Validate ``xml_text`` using bundled ``MaterialX`` (PyMaterialXCore) when installed."""
    try:
        import MaterialX as mx
    except ImportError:
        return {"sdk_available": False, "valid": True, "messages": []}
    doc = mx.createDocument()
    try:
        mx.readFromXmlString(doc, str(xml_text))
        ok, msg = doc.validate()
        msgs = [line.strip() for line in str(msg or "").splitlines() if line.strip()]
        return {"sdk_available": True, "sdk_version": getattr(mx, "__version__", ""), "valid": bool(ok), "messages": msgs}
    except Exception as err:
        return {"sdk_available": True, "sdk_version": getattr(mx, "__version__", ""), "valid": False, "messages": [str(err)]}
