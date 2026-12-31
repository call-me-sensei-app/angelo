# SPDX-FileCopyrightText: 2026 David Xu (dxu/wobble-fx, MIT reference math)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-shader 22-degree atmospheric ice-crystal halo, parhelia (sundogs) & vertical sun pillar.

Ports ``haloAt`` from ``dxu/wobble-fx/snow/docs/world/sky.mjs`` (MIT) into Blender Z-up
ShaderNode math so EEVEE Next and Cycles render identical crisp optical ice halos with
zero overhead when ``ice_halo == 0``.
"""

import math

ICE_HALO_GROUP = "Angelo Sky Ice Halo"
ICE_HALO_NODE = "Angelo Sky Ice Halo"


def _add(tree, kind, inputs=None, **attrs):
    node = tree.nodes.new(kind)
    for k, v in attrs.items():
        setattr(node, k, v)
    for k, v in (inputs or {}).items():
        sock = node.inputs[k]
        if hasattr(v, "node"):
            tree.links.new(v, sock)
        else:
            sock.default_value = v
    return node


def _m(tree, op, a, b=None, clamp=False):
    ins = {0: a}
    if b is not None:
        ins[1] = b
    return _add(tree, "ShaderNodeMath", ins, operation=op, use_clamp=clamp).outputs[0]


def _vm(tree, op, a, b=None, scale=None, out="Vector"):
    ins = {0: a}
    if b is not None:
        ins[1] = b
    if scale is not None:
        ins["Scale"] = scale
    return _add(tree, "ShaderNodeVectorMath", ins, operation=op).outputs[out]


def _ss(tree, val, lo, hi):
    node = _add(tree, "ShaderNodeMapRange", {"Value": val, "From Min": lo, "From Max": hi,
                                             "To Min": 0.0, "To Max": 1.0},
                interpolation_type="SMOOTHSTEP", clamp=True)
    return node.outputs["Result"]


def _ring_band(tree, apart_deg, center_deg, decay=0.85):
    past = _m(tree, "SUBTRACT", apart_deg, center_deg)
    edge = _ss(tree, past, -0.35, 0.30)
    tail = _m(tree, "EXPONENT", _m(tree, "MULTIPLY", _m(tree, "MAXIMUM", past, 0.0), -decay))
    return _m(tree, "MULTIPLY", edge, tail)


def _dog_band(tree, around_deg, center_deg, inv_cos_el, decay):
    shifted = _m(tree, "MULTIPLY", center_deg, inv_cos_el)
    beyond = _m(tree, "SUBTRACT", around_deg, shifted)
    edge = _ss(tree, beyond, -0.45, 0.35)
    tail = _m(tree, "EXPONENT", _m(tree, "MULTIPLY", _m(tree, "MAXIMUM", beyond, 0.0), -decay))
    return _m(tree, "MULTIPLY", edge, tail)


def build_ice_halo_group():
    """Return a reusable Z-up ShaderNodeTree computing 22-deg ice halo + parhelia + sun pillar."""
    import bpy
    group = bpy.data.node_groups.new(ICE_HALO_GROUP, "ShaderNodeTree")
    for name, stype, default in (
        ("Direction", "NodeSocketVector", (0.0, 1.0, 0.0)),
        ("Sun Direction", "NodeSocketVector", (0.0, 0.866, 0.5)),
        ("Sun Sky", "NodeSocketColor", (1.0, 0.96, 0.90, 1.0)),
        ("Strength", "NodeSocketFloat", 0.0),
        ("Cloud Cover", "NodeSocketFloat", 0.0),
    ):
        sock = group.interface.new_socket(name, in_out="INPUT", socket_type=stype)
        sock.default_value = default
    group.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")

    gin = _add(group, "NodeGroupInput")
    way = _vm(group, "NORMALIZE", gin.outputs["Direction"])
    sun = _vm(group, "NORMALIZE", gin.outputs["Sun Direction"])

    # Angular separation from sun (degrees) in Z-up.
    cos_ap = _m(group, "MAXIMUM", _m(group, "MINIMUM", _vm(group, "DOT_PRODUCT", way, sun, out="Value"), 1.0), -1.0)
    apart_deg = _m(group, "MULTIPLY", _m(group, "ARCCOSINE", cos_ap), 180.0 / math.pi)

    # Chromatic 22-degree circular ice-crystal halo (red inner edge at 21.6 deg, white washout outward).
    r_ring = _ring_band(group, apart_deg, 21.60, 0.85)
    g_ring = _ring_band(group, apart_deg, 21.85, 0.85)
    b_ring = _ring_band(group, apart_deg, 22.15, 0.85)
    ring_rgb = _add(group, "ShaderNodeCombineXYZ", {"X": r_ring, "Y": g_ring, "Z": b_ring}).outputs[0]
    ring_avg = _vm(group, "DOT_PRODUCT", ring_rgb, (0.34, 0.34, 0.34), out="Value")
    ring_mix = _vm(group, "ADD", _vm(group, "SCALE", ring_rgb, scale=0.62),
                   _vm(group, "SCALE", (1.0, 1.0, 1.0), scale=_m(group, "MULTIPLY", ring_avg, 0.38)))

    # Elevation difference (Z-up: way.z vs sun.z) and horizontal azimuth separation (way.xy vs sun.xy).
    w_xyz = _add(group, "ShaderNodeSeparateXYZ", {"Vector": way})
    s_xyz = _add(group, "ShaderNodeSeparateXYZ", {"Vector": sun})
    el_w = _m(group, "ARCSINE", _m(group, "MAXIMUM", _m(group, "MINIMUM", w_xyz.outputs["Z"], 1.0), -1.0))
    el_s = _m(group, "ARCSINE", _m(group, "MAXIMUM", _m(group, "MINIMUM", s_xyz.outputs["Z"], 1.0), -1.0))
    height_deg = _m(group, "MULTIPLY", _m(group, "SUBTRACT", el_w, el_s), 180.0 / math.pi)

    w_xy = _vm(group, "NORMALIZE", _add(group, "ShaderNodeCombineXYZ",
                                        {"X": w_xyz.outputs["X"], "Y": w_xyz.outputs["Y"], "Z": 0.0}).outputs[0])
    s_xy = _vm(group, "NORMALIZE", _add(group, "ShaderNodeCombineXYZ",
                                        {"X": s_xyz.outputs["X"], "Y": s_xyz.outputs["Y"], "Z": 0.0}).outputs[0])
    cos_az = _m(group, "MAXIMUM", _m(group, "MINIMUM", _vm(group, "DOT_PRODUCT", w_xy, s_xy, out="Value"), 1.0), -1.0)
    around_deg = _m(group, "MULTIPLY", _m(group, "ARCCOSINE", cos_az), 180.0 / math.pi)

    # Sundogs (parhelia) at +/- 22 deg azimuth scaled by 1/cos(sun_elev).
    cos_el_s = _m(group, "MAXIMUM", _m(group, "SQRT", _m(group, "MAXIMUM", _m(group, "SUBTRACT", 1.0,
                  _m(group, "MULTIPLY", s_xyz.outputs["Z"], s_xyz.outputs["Z"])), 0.0)), 0.4)
    inv_cos_el = _m(group, "DIVIDE", 1.0, cos_el_s)
    h_norm = _m(group, "DIVIDE", height_deg, 0.95)
    dog_v = _m(group, "EXPONENT", _m(group, "MULTIPLY", _m(group, "MULTIPLY", h_norm, h_norm), -1.0))
    d_r = _m(group, "MULTIPLY", _dog_band(group, around_deg, 21.5, inv_cos_el, 0.80), dog_v)
    d_g = _m(group, "MULTIPLY", _dog_band(group, around_deg, 22.1, inv_cos_el, 0.62), dog_v)
    d_b = _m(group, "MULTIPLY", _dog_band(group, around_deg, 22.9, inv_cos_el, 0.55), dog_v)
    dogs_rgb = _add(group, "ShaderNodeCombineXYZ", {"X": d_r, "Y": d_g, "Z": d_b}).outputs[0]

    # Vertical ice-plate sun pillar + milky forward ice-crystal veil.
    az_n = _m(group, "DIVIDE", around_deg, 0.6)
    pillar = _m(group, "MULTIPLY",
                _m(group, "EXPONENT", _m(group, "MULTIPLY", _m(group, "MULTIPLY", az_n, az_n), -1.0)),
                _m(group, "MULTIPLY",
                   _m(group, "EXPONENT", _m(group, "MULTIPLY", _m(group, "ABSOLUTE", height_deg), -0.30)),
                   _ss(group, height_deg, -1.5, 1.0)))
    veil = _m(group, "MULTIPLY", 0.018, _m(group, "EXPONENT", _m(group, "MULTIPLY", apart_deg, -0.035)))
    scalar_add = _m(group, "ADD", _m(group, "MULTIPLY", pillar, 0.12), veil)

    halo_sum = _vm(group, "ADD",
                   _vm(group, "ADD", _vm(group, "SCALE", ring_mix, scale=0.48), _vm(group, "SCALE", dogs_rgb, scale=0.52)),
                   _vm(group, "SCALE", (1.0, 1.0, 1.0), scale=scalar_add))

    # Gate by Strength, above-horizon sun, and (1 - 0.85 * Cloud Cover).
    sun_up = _ss(group, s_xyz.outputs["Z"], -0.02, 0.08)
    clear_sky = _m(group, "SUBTRACT", 1.0, _m(group, "MULTIPLY", gin.outputs["Cloud Cover"], 0.85), clamp=True)
    gain = _m(group, "MULTIPLY", gin.outputs["Strength"], _m(group, "MULTIPLY", sun_up, clear_sky))
    tinted = _vm(group, "MULTIPLY", _vm(group, "SCALE", halo_sum, scale=gain), gin.outputs["Sun Sky"])
    _add(group, "NodeGroupOutput", {"Color": tinted})
    return group


def eval_ice_halo_analytic(way_zup, sun_zup, strength=1.0, cloud_cover=0.0):
    """Pure-Python analytic mirror of ``build_ice_halo_group`` for unit tests & verification."""
    def _norm(v):
        l = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
        return (v[0] / l, v[1] / l, v[2] / l)
    def _ss_f(x, a, b):
        t = max(0.0, min(1.0, (x - a) / (b - a)))
        return t * t * (3.0 - 2.0 * t)
    w, s = _norm(way_zup), _norm(sun_zup)
    apart = math.degrees(math.acos(max(-1.0, min(1.0, w[0] * s[0] + w[1] * s[1] + w[2] * s[2]))))
    ring = []
    for c in (21.60, 21.85, 22.15):
        p = apart - c
        ring.append(_ss_f(p, -0.35, 0.30) * math.exp(-max(p, 0.0) * 0.85))
    r_avg = sum(ring) * 0.34
    ring = [0.62 * x + 0.38 * r_avg for x in ring]
    height = math.degrees(math.asin(max(-1.0, min(1.0, w[2]))) - math.asin(max(-1.0, min(1.0, s[2]))))
    wl = math.hypot(w[0], w[1]) or 1.0
    sl = math.hypot(s[0], s[1]) or 1.0
    around = math.degrees(math.acos(max(-1.0, min(1.0, (w[0] * s[0] + w[1] * s[1]) / (wl * sl)))))
    inv_c = 1.0 / max(0.4, math.sqrt(max(0.0, 1.0 - s[2] * s[2])))
    dv = math.exp(-((height / 0.95) ** 2))
    dogs = []
    for c, dec in ((21.5, 0.80), (22.1, 0.62), (22.9, 0.55)):
        b = around - c * inv_c
        dogs.append(_ss_f(b, -0.45, 0.35) * math.exp(-max(b, 0.0) * dec) * dv)
    pillar = math.exp(-((around / 0.6) ** 2)) * math.exp(-abs(height) * 0.30) * _ss_f(height, -1.5, 1.0)
    veil = 0.018 * math.exp(-apart * 0.035)
    gain = float(strength) * _ss_f(s[2], -0.02, 0.08) * max(0.0, 1.0 - 0.85 * float(cloud_cover))
    return tuple(round((0.48 * ring[i] + 0.52 * dogs[i] + 0.12 * pillar + veil) * gain, 6) for i in range(3))
