# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared-material-safe, lossless reversible Principled BSDF weathering shader splice.

Builds ONE reusable ``Angelo_Weathering_Shader`` ShaderNodeTree reading:
- per-mesh Geometry Nodes masks (``angelo_w_ground``, ``angelo_w_proximity``, ``angelo_w_crevice``,
  ``angelo_w_edge_wear``, ``angelo_w_slope_up``, ``angelo_w_drip``, ``angelo_w_rest``)
- per-object knobs on ``Object.angelo_weathering`` (``strength``, ``rust``, ``moss``, ``grime``,
  ``damp``, ``peel``, ``dust``, ``erosion``) via OBJECT Attribute nodes.

Objects without weathering read ``strength = 0.0`` and pass inputs through untouched.
Spliced links and material render settings are recorded in ``mat[SHADER_SPLICE_PROP]`` so
``remove_weathering_shader`` restores the exact pre-splice ``material_manager_ops`` SHA-256 fingerprint.
"""

from __future__ import annotations

import json

from .presets import LAYER_PALETTES
from .spec import (
    REST_ATTR_NAME,
    SHADER_GROUP_NAME,
    SHADER_NODE_NAME,
    SHADER_SPLICE_PROP,
)

_SPLICED_SOCKETS = ("Base Color", "Roughness", "Metallic", "Normal", "Alpha")


def _n(tree, idname, x=0, y=0, **props):
    node = tree.nodes.new(idname)
    node.location = (float(x), float(y))
    for k, v in props.items():
        if hasattr(node, k):
            setattr(node, k, v)
    return node


def _attr(tree, name, attr_type="GEOMETRY", x=0, y=0):
    a = _n(tree, "ShaderNodeAttribute", x, y, attribute_type=attr_type, attribute_name=name)
    return a


def _math(tree, op, a, b=0.0, clamp=True, x=0, y=0):
    m = _n(tree, "ShaderNodeMath", x, y, operation=op, use_clamp=clamp)
    if hasattr(a, "is_output"):
        tree.links.new(a, m.inputs[0])
    else:
        m.inputs[0].default_value = float(a)
    if len(m.inputs) > 1:
        if hasattr(b, "is_output"):
            tree.links.new(b, m.inputs[1])
        else:
            m.inputs[1].default_value = float(b)
    return m.outputs[0]


def _mix_color(tree, fac, col_a, col_b, blend="MIX", x=0, y=0):
    m = _n(tree, "ShaderNodeMix", x, y, data_type="RGBA", blend_type=blend, clamp_factor=True, clamp_result=True)
    if hasattr(fac, "is_output"):
        tree.links.new(fac, m.inputs["Factor"])
    else:
        m.inputs["Factor"].default_value = float(fac)
    if hasattr(col_a, "is_output"):
        tree.links.new(col_a, m.inputs[6])
    else:
        m.inputs[6].default_value = tuple(col_a)
    if hasattr(col_b, "is_output"):
        tree.links.new(col_b, m.inputs[7])
    else:
        m.inputs[7].default_value = tuple(col_b)
    return m.outputs[2]


def _mix_float(tree, fac, a, b, x=0, y=0):
    m = _n(tree, "ShaderNodeMix", x, y, data_type="FLOAT", clamp_factor=True, clamp_result=True)
    if hasattr(fac, "is_output"):
        tree.links.new(fac, m.inputs["Factor"])
    else:
        m.inputs["Factor"].default_value = float(fac)
    if hasattr(a, "is_output"):
        tree.links.new(a, m.inputs[2])
    else:
        m.inputs[2].default_value = float(a)
    if hasattr(b, "is_output"):
        tree.links.new(b, m.inputs[3])
    else:
        m.inputs[3].default_value = float(b)
    return m.outputs[0]


def _mix_vec(tree, fac, a, b, x=0, y=0):
    m = _n(tree, "ShaderNodeMix", x, y, data_type="VECTOR", clamp_factor=True)
    tree.links.new(fac, m.inputs["Factor"])
    tree.links.new(a, m.inputs[4])
    tree.links.new(b, m.inputs[5])
    return m.outputs[1]


def ensure_weathering_shader_group():
    """Return the shared ``Angelo_Weathering_Shader`` ShaderNodeTree, creating it once per .blend."""
    import bpy

    existing = bpy.data.node_groups.get(SHADER_GROUP_NAME)
    if existing is not None and existing.bl_idname == "ShaderNodeTree" and existing.get("angelo_weathering_group_v1"):
        return existing

    tree = bpy.data.node_groups.new(SHADER_GROUP_NAME, "ShaderNodeTree")
    tree["angelo_weathering_group_v1"] = True

    # Group interface: exact Principled BSDF sockets + Has Normal flag.
    in_defs = (
        ("Base Color", "NodeSocketColor", (0.5, 0.5, 0.5, 1.0)),
        ("Roughness", "NodeSocketFloat", 0.5),
        ("Metallic", "NodeSocketFloat", 0.0),
        ("Normal", "NodeSocketVector", (0.0, 0.0, 0.0)),
        ("Alpha", "NodeSocketFloat", 1.0),
        ("Has Normal", "NodeSocketFloat", 0.0),
    )
    for nm, st, dv in in_defs:
        s = tree.interface.new_socket(nm, in_out="INPUT", socket_type=st)
        s.default_value = dv
    for nm, st in (
        ("Base Color", "NodeSocketColor"),
        ("Roughness", "NodeSocketFloat"),
        ("Metallic", "NodeSocketFloat"),
        ("Normal", "NodeSocketVector"),
        ("Alpha", "NodeSocketFloat"),
    ):
        tree.interface.new_socket(nm, in_out="OUTPUT", socket_type=st)

    gi = _n(tree, "NodeGroupInput", -1600, 0)
    go = _n(tree, "NodeGroupOutput", 1600, 0)

    # Rest-safe 3D texture coordinates (falls back to Object coordinates if angelo_w_rest is unset/zero).
    tc = _n(tree, "ShaderNodeTexCoord", -1600, -480)
    rest_attr = _attr(tree, REST_ATTR_NAME, "GEOMETRY", -1600, -680)
    rest_len = _n(tree, "ShaderNodeVectorMath", -1380, -680, operation="LENGTH")
    tree.links.new(rest_attr.outputs["Vector"], rest_len.inputs[0])
    has_rest = _math(tree, "GREATER_THAN", rest_len.outputs["Value"], 1e-5, clamp=True, x=-1180, y=-680)
    coords = _mix_vec(tree, has_rest, tc.outputs["Object"], rest_attr.outputs["Vector"], x=-960, y=-560)

    # Per-pixel high-frequency and medium-frequency procedural noise (UV-free, EEVEE = Cycles, Detail=4 for fast compile/eval).
    n_med = _n(tree, "ShaderNodeTexNoise", -740, -480, noise_dimensions="3D")
    tree.links.new(coords, n_med.inputs["Vector"])
    n_med.inputs["Scale"].default_value = 3.5
    n_med.inputs["Detail"].default_value = 4.0
    n_med.inputs["Roughness"].default_value = 0.62

    n_fine = _n(tree, "ShaderNodeTexNoise", -740, -740, noise_dimensions="3D")
    tree.links.new(coords, n_fine.inputs["Vector"])
    n_fine.inputs["Scale"].default_value = 18.0
    n_fine.inputs["Detail"].default_value = 4.0
    n_fine.inputs["Roughness"].default_value = 0.68

    # Per-pixel analytic slope refinement (normal . +Z).
    geom_nd = _n(tree, "ShaderNodeNewGeometry", -1600, -960)
    dot_z = _n(tree, "ShaderNodeVectorMath", -1380, -960, operation="DOT_PRODUCT")
    tree.links.new(geom_nd.outputs["Normal"], dot_z.inputs[0])
    dot_z.inputs[1].default_value = (0.0, 0.0, 1.0)
    mr_up = _n(tree, "ShaderNodeMapRange", -1160, -960, interpolation_type="SMOOTHSTEP", clamp=True)
    mr_up.inputs["From Min"].default_value = 0.45
    mr_up.inputs["From Max"].default_value = 0.85
    tree.links.new(dot_z.outputs["Value"], mr_up.inputs["Value"])
    pixel_up = mr_up.outputs["Result"]

    # Read Geometry Nodes masks (GEOMETRY attributes).
    w_ground = _attr(tree, "angelo_w_ground", "GEOMETRY", -1380, 420).outputs["Fac"]
    w_prox = _attr(tree, "angelo_w_proximity", "GEOMETRY", -1380, 300).outputs["Fac"]
    w_crevice = _attr(tree, "angelo_w_crevice", "GEOMETRY", -1380, 180).outputs["Fac"]
    w_edge = _attr(tree, "angelo_w_edge_wear", "GEOMETRY", -1380, 60).outputs["Fac"]
    w_slope = _attr(tree, "angelo_w_slope_up", "GEOMETRY", -1380, -60).outputs["Fac"]
    w_drip = _attr(tree, "angelo_w_drip", "GEOMETRY", -1380, -180).outputs["Fac"]

    # Read per-object knobs (OBJECT attributes; 0 on unweathered objects -> untouched!).
    k_str = _attr(tree, "angelo_weathering.strength", "OBJECT", -1140, 660).outputs["Fac"]
    k_rust = _attr(tree, "angelo_weathering.rust", "OBJECT", -1140, 560).outputs["Fac"]
    k_moss = _attr(tree, "angelo_weathering.moss", "OBJECT", -1140, 460).outputs["Fac"]
    k_grime = _attr(tree, "angelo_weathering.grime", "OBJECT", -1140, 360).outputs["Fac"]
    k_damp = _attr(tree, "angelo_weathering.damp", "OBJECT", -1140, 260).outputs["Fac"]
    k_peel = _attr(tree, "angelo_weathering.peel", "OBJECT", -1140, 160).outputs["Fac"]
    k_dust = _attr(tree, "angelo_weathering.dust", "OBJECT", -1140, 60).outputs["Fac"]
    k_eros = _attr(tree, "angelo_weathering.erosion", "OBJECT", -1140, -40).outputs["Fac"]

    # Multi-scale organic breakup (medium blotches + fine micro-crust) so transitions look crisp at all distances.
    n_blend = _math(
        tree, "ADD",
        _math(tree, "MULTIPLY", n_med.outputs["Fac"], 0.70, x=-560, y=-440),
        _math(tree, "MULTIPLY", n_fine.outputs["Fac"], 0.30, x=-560, y=-540),
        clamp=True, x=-420, y=-480,
    )
    mr_n = _n(tree, "ShaderNodeMapRange", -260, -480, interpolation_type="SMOOTHSTEP", clamp=True)
    mr_n.inputs["From Min"].default_value = 0.26
    mr_n.inputs["From Max"].default_value = 0.70
    mr_n.inputs["To Min"].default_value = 0.20
    mr_n.inputs["To Max"].default_value = 1.0
    tree.links.new(n_blend, mr_n.inputs["Value"])
    n_mod = mr_n.outputs["Result"]

    # Layer factors (all multiplied by master strength k_str so k_str=0 => exact passthrough).
    # 1. Peel / exposed edge wear: convex edges + breakup.
    f_peel = _math(tree, "MULTIPLY", _math(tree, "MULTIPLY", w_edge, n_mod, x=-240, y=540),
                   _math(tree, "MULTIPLY", k_peel, k_str, x=-240, y=620), x=-40, y=560)
    # 2. Grime: crevices + contact proximity + ground splash.
    grime_geo = _math(tree, "MAXIMUM", _math(tree, "MAXIMUM", w_crevice, w_prox, x=-420, y=380),
                      _math(tree, "MULTIPLY", w_ground, 0.90, x=-420, y=300), x=-240, y=360)
    f_grime = _math(tree, "MULTIPLY", _math(tree, "MULTIPLY", grime_geo, n_mod, x=-60, y=360),
                    _math(tree, "MULTIPLY", k_grime, k_str, x=-60, y=440), x=120, y=380)
    # 3. Rust: drips + edges + proximity + ground splash.
    rust_geo = _math(
        tree, "MAXIMUM", w_drip,
        _math(tree, "MAXIMUM",
              _math(tree, "MULTIPLY", w_edge, 0.90, x=-420, y=180),
              _math(tree, "MAXIMUM",
                    _math(tree, "MULTIPLY", w_prox, 0.85, x=-420, y=100),
                    _math(tree, "MULTIPLY", w_ground, 0.70, x=-420, y=20), x=-240, y=80),
              x=-240, y=160),
        x=-60, y=180,
    )
    f_rust = _math(tree, "MULTIPLY", _math(tree, "MULTIPLY", rust_geo, n_mod, x=100, y=180),
                   _math(tree, "MULTIPLY", k_rust, k_str, x=100, y=260), x=280, y=200)
    # 4. Dampness: ground contact + crevices + contact splash.
    damp_geo = _math(tree, "MAXIMUM", w_ground, _math(tree, "MAXIMUM", _math(tree, "MULTIPLY", w_crevice, 0.6, x=-420, y=-20),
                     _math(tree, "MULTIPLY", w_prox, 0.45, x=-420, y=-90), x=-320, y=-40), x=-240, y=0)
    f_damp = _math(tree, "MULTIPLY", damp_geo, _math(tree, "MULTIPLY", k_damp, k_str, x=-240, y=80), x=-40, y=20)
    # 5. Moss: upward slope (geo max pixel) + ground/crevice moisture + noise patches.
    up_eff = _math(tree, "MAXIMUM", w_slope, pixel_up, x=-420, y=-180)
    moss_geo = _math(tree, "MAXIMUM", _math(tree, "MULTIPLY", up_eff, 0.85, x=-240, y=-180),
                     _math(tree, "MAXIMUM", w_ground, w_crevice, x=-240, y=-260), x=-60, y=-200)
    f_moss = _math(tree, "MULTIPLY", _math(tree, "MULTIPLY", moss_geo, n_mod, x=120, y=-200),
                   _math(tree, "MULTIPLY", k_moss, k_str, x=120, y=-120), x=300, y=-180)
    # 6. Dust: upward-facing dry surfaces.
    f_dust = _math(tree, "MULTIPLY", _math(tree, "MULTIPLY", up_eff, n_mod, x=120, y=-380),
                   _math(tree, "MULTIPLY", k_dust, k_str, x=120, y=-300), x=300, y=-340)

    # Layer colors (single source from presets.py linear PBR palettes, modulated by fine noise).
    rust_rgb = (*LAYER_PALETTES["rust"], 1.0)
    moss_rgb = (*LAYER_PALETTES["moss"], 1.0)
    grime_rgb = (*LAYER_PALETTES["grime"], 1.0)
    peel_rgb = (*LAYER_PALETTES["peel"], 1.0)
    dust_rgb = (*LAYER_PALETTES["dust"], 1.0)
    rust_var = _mix_color(tree, n_fine.outputs["Fac"], (rust_rgb[0] * 0.45, rust_rgb[1] * 0.35, rust_rgb[2] * 0.30, 1.0),
                          (min(1.0, rust_rgb[0] * 1.45), min(1.0, rust_rgb[1] * 1.25), min(1.0, rust_rgb[2] * 1.1), 1.0), x=300, y=680)
    moss_var = _mix_color(tree, n_fine.outputs["Fac"], (moss_rgb[0] * 0.50, moss_rgb[1] * 0.55, moss_rgb[2] * 0.45, 1.0),
                          (min(1.0, moss_rgb[0] * 1.4), min(1.0, moss_rgb[1] * 1.35), min(1.0, moss_rgb[2] * 1.2), 1.0), x=300, y=500)

    # Chain Base Color modifications cleanly from gi.outputs["Base Color"].
    col = gi.outputs["Base Color"]
    col = _mix_color(tree, f_peel, col, peel_rgb, x=560, y=420)
    col = _mix_color(tree, f_grime, col, grime_rgb, x=740, y=420)
    col = _mix_color(tree, f_rust, col, rust_var, x=920, y=420)
    # Dampness darkens porous albedo by ~65% (realistic wet concrete/brick/wood capillary rise).
    damp_dark = _mix_color(tree, 0.65, col, (0.025, 0.025, 0.022, 1.0), x=920, y=240)
    col = _mix_color(tree, f_damp, col, damp_dark, x=1100, y=420)
    col = _mix_color(tree, f_moss, col, moss_var, x=1260, y=420)
    col = _mix_color(tree, f_dust, col, dust_rgb, x=1420, y=420)

    # Chain Roughness (peel=0.22, grime=0.86, rust=0.90, moss=0.92, dust=0.88, damp=0.18 glossy wet!).
    rgh = gi.outputs["Roughness"]
    rgh = _mix_float(tree, f_peel, rgh, 0.22, x=560, y=60)
    rgh = _mix_float(tree, f_grime, rgh, 0.86, x=740, y=60)
    rgh = _mix_float(tree, f_rust, rgh, 0.90, x=920, y=60)
    rgh = _mix_float(tree, f_moss, rgh, 0.92, x=1100, y=60)
    rgh = _mix_float(tree, f_dust, rgh, 0.88, x=1260, y=60)
    rgh = _mix_float(tree, f_damp, rgh, 0.18, x=1420, y=60)

    # Chain Metallic (peel exposes bare metal, dielectric rust/grime/moss/dust drop metallic to 0).
    met = gi.outputs["Metallic"]
    met = _mix_float(tree, f_peel, met, 0.88, x=560, y=-160)
    non_metal = _math(tree, "MAXIMUM", _math(tree, "MAXIMUM", f_rust, f_moss, x=740, y=-160),
                      _math(tree, "MAXIMUM", f_grime, f_dust, x=740, y=-240), x=920, y=-160)
    met = _mix_float(tree, non_metal, met, 0.0, x=1160, y=-160)

    # Normal bump: resolves unlinked Normal safely via Has Normal -> Geometry.Normal (zero black-normal bug!).
    base_nrm = _mix_vec(tree, gi.outputs["Has Normal"], geom_nd.outputs["Normal"], gi.outputs["Normal"], x=740, y=-480)
    bump_amt = _math(tree, "MULTIPLY", _math(tree, "MAXIMUM", _math(tree, "MAXIMUM", f_rust, f_moss, x=920, y=-420), f_grime, x=1020, y=-420), 0.55, clamp=True, x=1140, y=-420)
    bump = _n(tree, "ShaderNodeBump", 1320, -480)
    bump.inputs["Distance"].default_value = 0.012
    tree.links.new(bump_amt, bump.inputs["Strength"])
    tree.links.new(n_fine.outputs["Fac"], bump.inputs["Height"])
    tree.links.new(base_nrm, bump.inputs["Normal"])

    # Rust-eaten edge alpha erosion (active only when erosion > 0 and strength > 0).
    # Softened 0.04 transition ramp avoids jagged hard binary edges under EEVEE dithered alpha.
    eros_eff = _math(tree, "MULTIPLY", k_eros, k_str, x=740, y=-760)
    eat_bias = _math(tree, "MAXIMUM", w_edge, w_ground, x=420, y=-860)
    eat_score = _math(
        tree, "ADD",
        _math(tree, "MULTIPLY", n_med.outputs["Fac"], 0.70, x=580, y=-800),
        _math(tree, "MULTIPLY", eat_bias, 0.35, x=580, y=-880),
        x=760, y=-840,
    )
    keep_thresh = _math(tree, "SUBTRACT", 1.05, _math(tree, "MULTIPLY", eros_eff, 0.68, x=760, y=-700), x=940, y=-760)
    margin = _math(tree, "SUBTRACT", keep_thresh, eat_score, clamp=False, x=1060, y=-820)
    mr_e = _n(tree, "ShaderNodeMapRange", 1180, -820, interpolation_type="SMOOTHSTEP", clamp=True)
    mr_e.inputs["From Min"].default_value = -0.02
    mr_e.inputs["From Max"].default_value = 0.02
    tree.links.new(margin, mr_e.inputs["Value"])
    keep_alpha = mr_e.outputs["Result"]
    # When eros_eff == 0, force exact alpha passthrough (= gi.Alpha).
    has_eros = _math(tree, "GREATER_THAN", eros_eff, 1e-4, clamp=True, x=1120, y=-680)
    alpha_out = _mix_float(tree, has_eros, gi.outputs["Alpha"], _math(tree, "MULTIPLY", gi.outputs["Alpha"], keep_alpha, x=1300, y=-800), x=1420, y=-740)

    tree.links.new(col, go.inputs["Base Color"])
    tree.links.new(rgh, go.inputs["Roughness"])
    tree.links.new(met, go.inputs["Metallic"])
    tree.links.new(bump.outputs["Normal"], go.inputs["Normal"])
    tree.links.new(alpha_out, go.inputs["Alpha"])
    return tree


def _find_principled(nt):
    if nt is None:
        return None
    # Prefer the Principled BSDF connected to the active Material Output.
    outs = [n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"]
    outs.sort(key=lambda n: not bool(getattr(n, "is_active_output", False)))
    for out in outs:
        surf = out.inputs.get("Surface")
        if surf and surf.is_linked:
            src = surf.links[0].from_node
            if src.type == "BSDF_PRINCIPLED":
                return src
    return next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)


def splice_weathering_shader(mat, *, enable_alpha_cutout: bool = False) -> tuple[bool, str]:
    """Splice ``Angelo_Weathering_Shader`` cleanly before ``mat``'s Principled BSDF.

    Idempotent: calling again on an already-spliced material updates only alpha render mode if needed.
    Returns ``(ok, detail_or_refusal_code)``.
    """
    if mat is None or getattr(mat, "library", None) is not None:
        return False, "WT_LINKED_DATA"
    if not getattr(mat, "use_nodes", False) or mat.node_tree is None:
        return False, "WT_NO_PRINCIPLED"
    nt = mat.node_tree
    bsdf = _find_principled(nt)
    if bsdf is None:
        return False, "WT_NO_PRINCIPLED"

    group_tree = ensure_weathering_shader_group()
    existing = next((n for n in nt.nodes if n.type == "GROUP" and n.name == SHADER_NODE_NAME), None)
    if existing is not None and SHADER_SPLICE_PROP in mat:
        existing.node_tree = group_tree
        if enable_alpha_cutout and hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "DITHERED"
        return True, "already_spliced"

    record = {
        "bsdf_name": bsdf.name,
        "prev_render_method": str(getattr(mat, "surface_render_method", "DITHERED")),
        "prev_transparent_shadow": bool(getattr(mat, "use_transparent_shadow", True)),
        "links": {},
        "defaults": {},
    }

    gnode = nt.nodes.new("ShaderNodeGroup")
    gnode.name = SHADER_NODE_NAME
    gnode.label = "Angelo Weathering"
    gnode.node_tree = group_tree
    gnode.location = (bsdf.location.x - 280.0, bsdf.location.y)

    for sname in _SPLICED_SOCKETS:
        sock = bsdf.inputs.get(sname)
        if sock is None:
            continue
        gin = gnode.inputs.get(sname)
        gout = gnode.outputs.get(sname)
        if gin is None or gout is None:
            continue
        if sock.is_linked:
            lk = sock.links[0]
            record["links"][sname] = {
                "from_node": lk.from_node.name,
                "from_socket": lk.from_socket.identifier or lk.from_socket.name,
                "from_socket_name": lk.from_socket.name,
            }
            from_sock = lk.from_socket
            nt.links.remove(lk)
            nt.links.new(from_sock, gin)
            if sname == "Normal" and "Has Normal" in gnode.inputs:
                gnode.inputs["Has Normal"].default_value = 1.0
        else:
            dv = getattr(sock, "default_value", None)
            if dv is not None:
                if hasattr(dv, "__len__"):
                    vals = [float(x) for x in dv]
                    record["defaults"][sname] = vals
                    gin.default_value = vals
                else:
                    record["defaults"][sname] = float(dv)
                    gin.default_value = float(dv)
            if sname == "Normal" and "Has Normal" in gnode.inputs:
                gnode.inputs["Has Normal"].default_value = 0.0
        nt.links.new(gout, sock)

    if enable_alpha_cutout and hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"

    mat[SHADER_SPLICE_PROP] = json.dumps(record, sort_keys=True)
    return True, "spliced"


def remove_weathering_shader(mat) -> bool:
    """Losslessly unsplice ``Angelo_Weathering_Shader`` and restore original links & render settings."""
    if mat is None or getattr(mat, "library", None) is not None or mat.node_tree is None:
        return False
    raw = mat.get(SHADER_SPLICE_PROP)
    nt = mat.node_tree
    gnode = next((n for n in nt.nodes if n.type == "GROUP" and n.name == SHADER_NODE_NAME), None)
    if gnode is None and raw is None:
        return False

    record = json.loads(raw) if isinstance(raw, str) else {}
    bsdf = nt.nodes.get(record.get("bsdf_name", "")) or _find_principled(nt)

    if bsdf is not None:
        for sname in _SPLICED_SOCKETS:
            sock = bsdf.inputs.get(sname)
            if sock is None:
                continue
            if gnode is not None:
                for lk in list(sock.links):
                    if lk.from_node == gnode:
                        nt.links.remove(lk)
            # Never clobber user-authored links wired into the BSDF after splicing.
            if sock.is_linked:
                continue
            link_info = (record.get("links") or {}).get(sname)
            if link_info:
                src_node = nt.nodes.get(link_info.get("from_node", ""))
                if src_node is not None:
                    src_sock = next(
                        (s for s in src_node.outputs if s.identifier == link_info.get("from_socket")),
                        None,
                    ) or src_node.outputs.get(link_info.get("from_socket_name", ""))
                    if src_sock is not None:
                        nt.links.new(src_sock, sock)
            elif sname in (record.get("defaults") or {}):
                dv = record["defaults"][sname]
                try:
                    sock.default_value = dv
                except Exception:
                    pass

    if gnode is not None:
        nt.nodes.remove(gnode)

    if "prev_render_method" in record and hasattr(mat, "surface_render_method"):
        try:
            mat.surface_render_method = str(record["prev_render_method"])
        except Exception:
            pass
    if "prev_transparent_shadow" in record and hasattr(mat, "use_transparent_shadow"):
        try:
            mat.use_transparent_shadow = bool(record["prev_transparent_shadow"])
        except Exception:
            pass

    if SHADER_SPLICE_PROP in mat:
        del mat[SHADER_SPLICE_PROP]
    return True


__all__ = (
    "SHADER_GROUP_NAME",
    "SHADER_NODE_NAME",
    "SHADER_SPLICE_PROP",
    "ensure_weathering_shader_group",
    "remove_weathering_shader",
    "splice_weathering_shader",
)
