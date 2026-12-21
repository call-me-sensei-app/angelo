# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python MaterialX v1.39 OpenPBR Surface XML serializer, parser, and BSDF mapper (NO_NUMPY_OK)."""

import json
import math
import xml.etree.ElementTree as ET

from .openpbr_spec import OPENPBR_DEFAULTS, OPENPBR_PROP
from .refusal_codes import RefusalError

MTLX_VERSION = "1.39"
MAX_MTLX_BYTES = 10 * 1024 * 1024

_PARAM_TYPES = {
    "base_weight": "float",
    "base_color": "color3",
    "base_diffuse_roughness": "float",
    "base_metalness": "float",
    "specular_weight": "float",
    "specular_color": "color3",
    "specular_roughness": "float",
    "specular_ior": "float",
    "specular_anisotropy": "float",
    "transmission_weight": "float",
    "transmission_dispersion_scale": "float",
    "transmission_dispersion_abbe_number": "float",
    "subsurface_weight": "float",
    "subsurface_radius": "float",
    "coat_weight": "float",
    "coat_color": "color3",
    "coat_roughness": "float",
    "coat_ior": "float",
    "fuzz_weight": "float",
    "fuzz_color": "color3",
    "fuzz_roughness": "float",
    "thin_film_thickness": "float",
    "thin_film_ior": "float",
    "emission_luminance": "float",
    "emission_color": "color3",
    "geometry_opacity": "float",
    "geometry_thin_walled": "boolean",
}


def _safe_id(name, fallback="OpenPBR_Mat"):
    cleaned = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in str(name or fallback))
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"M_{cleaned}"
    return cleaned


def _format_val(kind, val):
    if kind == "color3":
        c = list(val)[:3]
        return f"{float(c[0]):.6f}, {float(c[1]):.6f}, {float(c[2]):.6f}"
    if kind == "boolean":
        return "true" if bool(val) else "false"
    return f"{float(val):.6f}"


def read_mtlx_file(path):
    """Read a MaterialX file after enforcing existence and MAX_MTLX_BYTES before loading into memory."""
    if not path.is_file():
        raise RefusalError(f"materialx_io file not found: {path}", code="VALIDATION")
    if path.stat().st_size > MAX_MTLX_BYTES:
        raise RefusalError(f"MaterialX file exceeds {MAX_MTLX_BYTES // (1024 * 1024)} MB safety limit", code="VALIDATION")
    return path.read_text(encoding="utf-8")


def _parse_val(kind, text_val):
    if kind == "color3":
        parts = []
        for x in str(text_val).split(",")[:3]:
            try:
                fv = float(x.strip())
            except (TypeError, ValueError) as err:
                raise RefusalError(f"Invalid color component in MaterialX: {x!r}", code="VALIDATION") from err
            if not math.isfinite(fv):
                raise RefusalError(f"Non-finite color component in MaterialX: {x!r}", code="VALIDATION")
            parts.append(max(0.0, min(1.0, fv)))
        while len(parts) < 3:
            parts.append(0.8)
        return [parts[0], parts[1], parts[2], 1.0]
    if kind == "boolean":
        return str(text_val).strip().lower() in {"1", "true", "yes"}
    try:
        fv = float(text_val)
    except (TypeError, ValueError) as err:
        raise RefusalError(f"Invalid float value in MaterialX: {text_val!r}", code="VALIDATION") from err
    if not math.isfinite(fv):
        raise RefusalError(f"Non-finite float value in MaterialX: {text_val!r}", code="VALIDATION")
    return fv


_BSDF_TO_MTLX_PORT = {
    "Base Color": ("base_color", "color3"),
    "Roughness": ("specular_roughness", "float"),
    "Metallic": ("base_metalness", "float"),
    "Normal": ("geometry_normal", "vector3"),
}


def _export_shader_nodegraph(root, mat_id, node_tree):
    """Serialize connected Blender procedural/image shader nodes into a MaterialX <nodegraph>."""
    if node_tree is None:
        return None, {}
    bsdf = next((n for n in node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return None, {}
    ng_name = f"{mat_id}_NG"
    ng_el = None
    bound_ports = {}
    exported = {}
    visiting = set()

    def _emit_node(node, depth=0):
        if node.name in exported:
            return exported[node.name]
        if node.name in visiting or depth > 64:
            raise RefusalError(f"MaterialX export detected cyclic or over-deep shader graph at '{node.name}'", code="VALIDATION")
        visiting.add(node.name)
        try:
            return _emit_node_body(node, depth)
        finally:
            visiting.discard(node.name)

    def _emit_node_body(node, depth):
        nid = _safe_id(node.name, "N")
        if node.type == "TEX_IMAGE" and getattr(node, "image", None) is not None:
            el = ET.SubElement(ng_el, "image", {"name": nid, "type": "color3"})
            fp = getattr(node.image, "filepath", "") or node.image.name
            ET.SubElement(el, "input", {"name": "file", "type": "filename", "value": str(fp)})
            exported[node.name] = (nid, "color3")
            return nid, "color3"
        if node.type == "TEX_NOISE":
            el = ET.SubElement(ng_el, "fractal3d", {"name": nid, "type": "float"})
            sc = float(node.inputs["Scale"].default_value) if "Scale" in node.inputs else 5.0
            det = max(1, int(round(float(node.inputs["Detail"].default_value)))) if "Detail" in node.inputs else 3
            ET.SubElement(el, "input", {"name": "amplitude", "type": "float", "value": f"{sc:.4f}"})
            ET.SubElement(el, "input", {"name": "octaves", "type": "integer", "value": str(det)})
            exported[node.name] = (nid, "float")
            return nid, "float"
        if node.type == "MIX" and getattr(node, "data_type", "") == "RGBA":
            el = ET.SubElement(ng_el, "mix", {"name": nid, "type": "color3"})
            fac = float(node.inputs[0].default_value) if len(node.inputs) > 0 else 0.5
            ET.SubElement(el, "input", {"name": "mix", "type": "float", "value": f"{fac:.6f}"})
            for idx_s, mport in ((6, "bg"), (7, "fg")):
                if idx_s < len(node.inputs):
                    inp = node.inputs[idx_s]
                    if inp.is_linked:
                        src_id, _ = _emit_node(inp.links[0].from_node, depth + 1)
                        ET.SubElement(el, "input", {"name": mport, "type": "color3", "nodename": src_id})
                    else:
                        ET.SubElement(el, "input", {"name": mport, "type": "color3", "value": _format_val("color3", inp.default_value)})
            exported[node.name] = (nid, "color3")
            return nid, "color3"
        if node.type == "NORMAL_MAP":
            el = ET.SubElement(ng_el, "normalmap", {"name": nid, "type": "vector3"})
            st = float(node.inputs["Strength"].default_value) if "Strength" in node.inputs else 1.0
            ET.SubElement(el, "input", {"name": "scale", "type": "float", "value": f"{st:.4f}"})
            if node.inputs["Color"].is_linked:
                src_id, _ = _emit_node(node.inputs["Color"].links[0].from_node, depth + 1)
                ET.SubElement(el, "input", {"name": "in", "type": "vector3", "nodename": src_id})
            exported[node.name] = (nid, "vector3")
            return nid, "vector3"
        # Generic fallback constant
        el = ET.SubElement(ng_el, "constant", {"name": nid, "type": "float"})
        ET.SubElement(el, "input", {"name": "value", "type": "float", "value": "0.500000"})
        exported[node.name] = (nid, "float")
        return nid, "float"

    for b_sock, (m_port, m_type) in _BSDF_TO_MTLX_PORT.items():
        sock = bsdf.inputs.get(b_sock)
        if sock is None or not sock.is_linked:
            continue
        if ng_el is None:
            ng_el = ET.SubElement(root, "nodegraph", {"name": ng_name})
        src_id, _src_t = _emit_node(sock.links[0].from_node)
        out_name = f"out_{m_port}"
        ET.SubElement(ng_el, "output", {"name": out_name, "type": m_type, "nodename": src_id})
        bound_ports[m_port] = (ng_name, out_name, m_type)
    return ng_name if ng_el is not None else None, bound_ports


def openpbr_to_mtlx_xml(material_name, params, node_tree=None):
    """Serialize OpenPBR Surface parameters + connected procedural/image nodegraph to MaterialX v1.39 XML."""
    merged = {k: list(v) if isinstance(v, (list, tuple)) else v for k, v in OPENPBR_DEFAULTS.items()}
    for k, v in params.items():
        if k in _PARAM_TYPES and v is not None:
            merged[k] = list(v)[:4] if _PARAM_TYPES[k] == "color3" else v
    mat_id = _safe_id(material_name or "OpenPBR_Material")
    shader_id = f"{mat_id}_OpenPBR"

    root = ET.Element("materialx", {"version": MTLX_VERSION})
    _ng_name, bound_ports = _export_shader_nodegraph(root, mat_id, node_tree)
    shader = ET.SubElement(root, "open_pbr_surface", {"name": shader_id, "type": "surfaceshader"})
    for key, ptype in _PARAM_TYPES.items():
        if key in bound_ports:
            ng_n, out_n, _mt = bound_ports[key]
            ET.SubElement(shader, "input", {"name": key, "type": ptype, "nodegraph": ng_n, "output": out_n})
        else:
            ET.SubElement(shader, "input", {"name": key, "type": ptype, "value": _format_val(ptype, merged[key])})
    if "geometry_normal" in bound_ports:
        ng_n, out_n, _mt = bound_ports["geometry_normal"]
        ET.SubElement(shader, "input", {"name": "geometry_normal", "type": "vector3", "nodegraph": ng_n, "output": out_n})
    mat_el = ET.SubElement(root, "surfacematerial", {"name": mat_id, "type": "material"})
    ET.SubElement(mat_el, "input", {"name": "surfaceshader", "type": "surfaceshader", "nodename": shader_id})
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def parse_mtlx_xml(xml_text):
    """Parse and validate a MaterialX OpenPBR Surface XML string (rejects DTD/ENTITY & oversized payloads)."""
    raw = str(xml_text or "").strip()
    if len(raw.encode("utf-8")) > MAX_MTLX_BYTES:
        raise RefusalError(f"MaterialX XML exceeds maximum size ({MAX_MTLX_BYTES} bytes)", code="VALIDATION")
    upper = raw.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise RefusalError("Refusing XML containing DTD/ENTITY declarations", code="VALIDATION")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as err:
        raise RefusalError(f"Invalid MaterialX XML: {err}", code="VALIDATION") from err
    if root.tag != "materialx":
        raise RefusalError(f"Expected <materialx> root element, got <{root.tag}>", code="VALIDATION")
    shader_el = root.find("open_pbr_surface")
    if shader_el is None:
        raise RefusalError("MaterialX document contains no <open_pbr_surface> node", code="VALIDATION")

    params = {k: list(v) if isinstance(v, (list, tuple)) else v for k, v in OPENPBR_DEFAULTS.items()}
    shader_port_outputs = {}
    for inp in shader_el.findall("input"):
        key = inp.attrib.get("name")
        if inp.attrib.get("nodegraph") and inp.attrib.get("output"):
            shader_port_outputs[key] = (inp.attrib["nodegraph"], inp.attrib["output"])
            continue
        if key not in _PARAM_TYPES:
            continue
        val_str = inp.attrib.get("value")
        if val_str is None:
            continue
        params[key] = _parse_val(_PARAM_TYPES[key], val_str)

    # Parse optional <nodegraph> procedural/image subgraphs
    graph_nodes = {}
    graph_outputs = {}
    for ng_el in root.findall("nodegraph"):
        ng_n = ng_el.attrib.get("name", "NG")
        for child in ng_el:
            if child.tag == "output":
                graph_outputs[(ng_n, child.attrib.get("name"))] = child.attrib.get("nodename")
            else:
                inps = {i.attrib.get("name"): dict(i.attrib) for i in child.findall("input")}
                graph_nodes[(ng_n, child.attrib.get("name"))] = {"kind": child.tag, "inputs": inps}

    mat_el = root.find("surfacematerial")
    mat_name = (mat_el.attrib.get("name") if mat_el is not None else None) or shader_el.attrib.get("name") or "Imported_OpenPBR"
    return {
        "version": root.attrib.get("version", MTLX_VERSION),
        "material_name": mat_name,
        "shader_name": shader_el.attrib.get("name", f"{mat_name}_OpenPBR"),
        "params": params,
        "nodegraph": {"nodes": graph_nodes, "outputs": graph_outputs, "bindings": shader_port_outputs},
    }


def _set_sock(bsdf, name, val):
    sock = bsdf.inputs.get(name)
    if sock is not None:
        sock.default_value = val


def _safe_mtlx_float(val, default):
    try:
        fv = float(val)
        return fv if math.isfinite(fv) else default
    except (TypeError, ValueError):
        return default


def _rebuild_mtlx_nodegraph(nt, bsdf, nodegraph):
    """Instantiate parsed MaterialX <nodegraph> nodes (with cycle guard) and wire into Principled BSDF."""
    if not nodegraph or not nodegraph.get("bindings"):
        return 0
    nodes_def = nodegraph.get("nodes", {})
    outputs_def = nodegraph.get("outputs", {})
    created = {}
    visiting = set()
    port_to_bsdf = {v[0]: k for k, v in _BSDF_TO_MTLX_PORT.items()}

    def _build(ng_n, n_name, depth=0):
        key = (ng_n, n_name)
        if key in created:
            return created[key]
        if key in visiting or depth > 64:
            raise RefusalError(f"Cycle or over-deep MaterialX nodegraph at {ng_n}:{n_name}", code="VALIDATION")
        spec = nodes_def.get(key)
        if not spec:
            return None
        visiting.add(key)
        try:
            kind, inps = spec["kind"], spec["inputs"]
            if kind in {"fractal3d", "noise2d"}:
                nd = nt.nodes.new("ShaderNodeTexNoise")
                if "amplitude" in inps and inps["amplitude"].get("value"):
                    nd.inputs["Scale"].default_value = _safe_mtlx_float(inps["amplitude"]["value"], 5.0)
                if "octaves" in inps and inps["octaves"].get("value"):
                    nd.inputs["Detail"].default_value = _safe_mtlx_float(inps["octaves"]["value"], 3.0)
                created[key] = (nd, nd.outputs["Fac"])
            elif kind in {"image", "tiledimage"}:
                nd = nt.nodes.new("ShaderNodeTexImage")
                nd.label = str(inps.get("file", {}).get("value", n_name))
                created[key] = (nd, nd.outputs["Color"])
            elif kind == "mix":
                nd = nt.nodes.new("ShaderNodeMix")
                nd.data_type = "RGBA"
                if "mix" in inps and inps["mix"].get("value"):
                    nd.inputs[0].default_value = max(0.0, min(1.0, _safe_mtlx_float(inps["mix"]["value"], 0.5)))
                for mport, idx_s in (("bg", 6), ("fg", 7)):
                    if mport in inps:
                        if inps[mport].get("nodename"):
                            sub = _build(ng_n, inps[mport]["nodename"], depth + 1)
                            if sub is not None:
                                nt.links.new(sub[1], nd.inputs[idx_s])
                        elif inps[mport].get("value"):
                            nd.inputs[idx_s].default_value = tuple(_parse_val("color3", inps[mport]["value"]))
                created[key] = (nd, nd.outputs[2])
            elif kind == "normalmap":
                nd = nt.nodes.new("ShaderNodeNormalMap")
                if "scale" in inps and inps["scale"].get("value"):
                    nd.inputs["Strength"].default_value = _safe_mtlx_float(inps["scale"]["value"], 1.0)
                if "in" in inps and inps["in"].get("nodename"):
                    sub = _build(ng_n, inps["in"]["nodename"], depth + 1)
                    if sub is not None:
                        nt.links.new(sub[1], nd.inputs["Color"])
                created[key] = (nd, nd.outputs["Normal"])
            else:
                return None
            return created[key]
        finally:
            visiting.discard(key)

    wired = 0
    for m_port, (ng_n, out_n) in nodegraph["bindings"].items():
        b_sock = port_to_bsdf.get(m_port)
        root_n = outputs_def.get((ng_n, out_n))
        if not b_sock or not root_n or b_sock not in bsdf.inputs:
            continue
        built = _build(ng_n, root_n)
        if built is not None:
            nt.links.new(built[1], bsdf.inputs[b_sock])
            wired += 1
    return wired


def sync_openpbr_to_principled(mat, params, nodegraph=None):
    """Store exact OpenPBR metadata on Material and map physically onto Blender 5.3 Principled BSDF."""
    merged = {k: list(v) if isinstance(v, (list, tuple)) else v for k, v in OPENPBR_DEFAULTS.items()}
    for k, v in params.items():
        if k in _PARAM_TYPES and v is not None:
            if _PARAM_TYPES[k] == "color3":
                c = [float(x) for x in list(v)[:3]]
                merged[k] = [c[0], c[1], c[2], 1.0]
            elif _PARAM_TYPES[k] == "boolean":
                merged[k] = bool(v)
            else:
                merged[k] = float(v)

    mat[OPENPBR_PROP] = json.dumps(merged)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None) or nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    bw = float(merged["base_weight"])
    bc = merged["base_color"]
    _set_sock(bsdf, "Base Color", (bc[0] * bw, bc[1] * bw, bc[2] * bw, 1.0))
    _set_sock(bsdf, "Diffuse Roughness", float(merged["base_diffuse_roughness"]))
    _set_sock(bsdf, "Metallic", float(merged["base_metalness"]))
    _set_sock(bsdf, "Specular IOR Level", min(1.0, 0.5 * float(merged["specular_weight"])))
    _set_sock(bsdf, "Specular Tint", tuple(merged["specular_color"][:4]))
    _set_sock(bsdf, "Roughness", float(merged["specular_roughness"]))
    _set_sock(bsdf, "IOR", float(merged["specular_ior"]))
    _set_sock(bsdf, "Anisotropic", float(merged["specular_anisotropy"]))
    _set_sock(bsdf, "Transmission Weight", float(merged["transmission_weight"]))
    _set_sock(bsdf, "Transmission Dispersion Scale", float(merged["transmission_dispersion_scale"]))
    _set_sock(bsdf, "Transmission Dispersion Abbe Number", float(merged["transmission_dispersion_abbe_number"]))
    _set_sock(bsdf, "Subsurface Weight", float(merged["subsurface_weight"]))
    _set_sock(bsdf, "Subsurface Scale", float(merged["subsurface_radius"]))
    _set_sock(bsdf, "Coat Weight", float(merged["coat_weight"]))
    _set_sock(bsdf, "Coat Tint", tuple(merged["coat_color"][:4]))
    _set_sock(bsdf, "Coat Roughness", float(merged["coat_roughness"]))
    _set_sock(bsdf, "Coat IOR", float(merged["coat_ior"]))
    _set_sock(bsdf, "Sheen Weight", float(merged["fuzz_weight"]))
    _set_sock(bsdf, "Sheen Tint", tuple(merged["fuzz_color"][:4]))
    _set_sock(bsdf, "Sheen Roughness", float(merged["fuzz_roughness"]))
    _set_sock(bsdf, "Thin Film Thickness", float(merged["thin_film_thickness"]))
    _set_sock(bsdf, "Thin Film IOR", float(merged["thin_film_ior"]))
    _set_sock(bsdf, "Emission Strength", float(merged["emission_luminance"]))
    _set_sock(bsdf, "Emission Color", tuple(merged["emission_color"][:4]))
    _set_sock(bsdf, "Alpha", float(merged["geometry_opacity"]))
    _set_sock(bsdf, "Thin Wall", bool(merged["geometry_thin_walled"]))
    if nodegraph:
        _rebuild_mtlx_nodegraph(nt, bsdf, nodegraph)
    from . import node_graph_coauthor
    node_graph_coauthor.tidy_and_frame_node_tree(nt, add_frames=True, add_reroutes=True)
    return merged


def read_openpbr_from_material(mat):
    """Read lossless OpenPBR parameter dict from Material metadata or fallback Principled BSDF sockets."""
    raw = mat.get(OPENPBR_PROP)
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    merged = {k: list(v) if isinstance(v, (list, tuple)) else v for k, v in OPENPBR_DEFAULTS.items()}
    nt = getattr(mat, "node_tree", None)
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None) if nt else None
    if bsdf is None:
        return merged

    def _get(name, default):
        s = bsdf.inputs.get(name)
        return s.default_value if s is not None else default

    bc = list(_get("Base Color", (0.8, 0.8, 0.8, 1.0)))[:4]
    merged["base_color"] = [bc[0], bc[1], bc[2], 1.0]
    merged["base_diffuse_roughness"] = float(_get("Diffuse Roughness", 0.0))
    merged["base_metalness"] = float(_get("Metallic", 0.0))
    merged["specular_weight"] = float(_get("Specular IOR Level", 0.5)) * 2.0
    sc = list(_get("Specular Tint", (1.0, 1.0, 1.0, 1.0)))[:4]
    merged["specular_color"] = [sc[0], sc[1], sc[2], 1.0]
    merged["specular_roughness"] = float(_get("Roughness", 0.3))
    merged["specular_ior"] = float(_get("IOR", 1.5))
    merged["specular_anisotropy"] = float(_get("Anisotropic", 0.0))
    merged["transmission_weight"] = float(_get("Transmission Weight", 0.0))
    merged["transmission_dispersion_scale"] = float(_get("Transmission Dispersion Scale", 0.0))
    merged["transmission_dispersion_abbe_number"] = float(_get("Transmission Dispersion Abbe Number", 20.0))
    merged["subsurface_weight"] = float(_get("Subsurface Weight", 0.0))
    merged["subsurface_radius"] = float(_get("Subsurface Scale", 0.02))
    merged["coat_weight"] = float(_get("Coat Weight", 0.0))
    cc = list(_get("Coat Tint", (1.0, 1.0, 1.0, 1.0)))[:4]
    merged["coat_color"] = [cc[0], cc[1], cc[2], 1.0]
    merged["coat_roughness"] = float(_get("Coat Roughness", 0.05))
    merged["coat_ior"] = float(_get("Coat IOR", 1.5))
    merged["fuzz_weight"] = float(_get("Sheen Weight", 0.0))
    fc = list(_get("Sheen Tint", (1.0, 1.0, 1.0, 1.0)))[:4]
    merged["fuzz_color"] = [fc[0], fc[1], fc[2], 1.0]
    merged["fuzz_roughness"] = float(_get("Sheen Roughness", 0.5))
    merged["thin_film_thickness"] = float(_get("Thin Film Thickness", 0.0))
    merged["thin_film_ior"] = float(_get("Thin Film IOR", 1.5))
    merged["emission_luminance"] = float(_get("Emission Strength", 0.0))
    ec = list(_get("Emission Color", (1.0, 1.0, 1.0, 1.0)))[:4]
    merged["emission_color"] = [ec[0], ec[1], ec[2], 1.0]
    merged["geometry_opacity"] = float(_get("Alpha", 1.0))
    merged["geometry_thin_walled"] = bool(_get("Thin Wall", False))
    return merged
