# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reusable Blender 5.3 Material Lighting NPR stylized shader node group.

Builds the ``AngeloNPRStylized`` ``ShaderNodeTree`` using Blender 5.3's native
per-light EEVEE lighting nodes (``ShaderNodeLightEvaluation`` in both DIFFUSE
and GLOSSY modes, ``ShaderNodeLightInfo``, ``ShaderNodeShadowRaycast``, and
``ShaderNodeLightAccumulation``) with clean artist-facing sockets and dual
``EEVEE`` / ``CYCLES`` material-output helpers.

Design invariants:
- Half-Lambert per-light angle (``dot(N, Direction) * 0.5 + 0.5``) paired with
  distance-normalized intensity ``clamp(Power / max(Distance^2, 0.25), 0, 1) * Mask``
  works consistently across Sun, Point, Spot and Area lights at any distance.
- Energy-conserving diffuse delta ``max(0, BaseColor * AO - ShadowColor * AO * ShadowFloor)``
  plus calibrated ``ShadowFill`` emission renders exact shadow color in shadow
  and exact base color under key light without AgX/Standard blowout or washout.
- Warm terminator subsurface scatter routes through ``LightAccumulation.Transmission``
  and per-light stylized LTC specular + light-gated directional Fresnel rim route
  through ``LightAccumulation.Glossy``, preserving native EEVEE render passes and
  ``shader_tree_link_error`` validity across Metal, Vulkan and OpenGL.
- Every softness/width divisor is floored (>= 0.002) so boundary slider values
  (e.g. ``Shadow Softness = 0.0``) produce razor-crisp edges with zero NaNs.
"""

import math

NPR_GROUP_NAME = 'AngeloNPRStylized'
NPR_GROUP_VERSION = 2
NPR_GROUP_TAG = 'angelo_npr_stylized_group'
SMOOTH_RIM_NORMAL_ATTR = 'angelo_smooth_normal'

NPR_REQUIRED_INPUTS = (
    'Base Color',
    'Shadow Color',
    'Shadow Floor',
    'AO Factor',
    'Shadow Threshold',
    'Shadow Softness',
    'Midtone Threshold',
    'Midtone Strength',
    'Terminator Color',
    'Terminator Width',
    'Terminator Strength',
    'Cast Shadow Softness',
    'Cast Shadow Threshold',
    'Cast Shadow Crispness',
    'Specular Color',
    'Specular Strength',
    'Specular Roughness',
    'Specular Threshold',
    'Specular Softness',
    'Rim Color',
    'Rim Strength',
    'Rim Threshold',
    'Rim Softness',
    'Rim Light Gating',
    'Rim Ridge Guard',
    'Backlit Color',
    'Backlit Strength',
    'Normal',
    'Rim Normal',
)


def _by_id(sockets, identifier):
    return next(sock for sock in sockets if sock.identifier == identifier)


def hl_threshold_from_toon_size(size):
    """Map Cycles ``ShaderNodeBsdfToon.Size`` (angular cone in [0, 1]) to Half-Lambert threshold."""
    s = max(0.05, min(1.0, float(size)))
    return max(0.38, min(0.86, 0.50 + 0.36 * math.cos(s * (math.pi * 0.5))))


def default_terminator_linear(base_lin, shadow_lin):
    """Derive a chroma-aware stylized terminator scatter tint in scene-linear RGBA.

    Saturated warm skin receives a lively coral-peach subsurface glow; colored hair/cloth
    receives a hue-shifted rich accent; near-achromatic white/grey fabric stays clean and
    neutral so white shirts never pick up artificial orange stripes.
    """
    br, bg, bb = float(base_lin[0]), float(base_lin[1]), float(base_lin[2])
    sr, sg, sb = float(shadow_lin[0]), float(shadow_lin[1]), float(shadow_lin[2])
    chroma = max(br, bg, bb) - min(br, bg, bb)
    warm_w = min(1.0, max(0.0, (chroma - 0.04) / 0.16))
    # Rich warm coral-peach scatter for colored/skin materials, clean soft neutral for whites/greys.
    wr = min(1.0, max(0.0, (0.76 * br + 0.24 * sr) * 1.15 + 0.08))
    wg = min(1.0, max(0.0, (0.34 * bg + 0.22 * sg) * 0.82))
    wb = min(1.0, max(0.0, (0.20 * bb + 0.28 * sb) * 0.65))
    nr = min(1.0, max(0.0, (0.45 * br + 0.55 * sr) * 0.25))
    ng_ = min(1.0, max(0.0, (0.45 * bg + 0.55 * sg) * 0.25))
    nb = min(1.0, max(0.0, (0.45 * bb + 0.55 * sb) * 0.28))
    r = nr + (wr - nr) * warm_w
    g = ng_ + (wg - ng_) * warm_w
    b = nb + (wb - nb) * warm_w
    return (r, g, b, 1.0)


def _add_socket(tree, name, in_out, socket_type, default=None, *,
                min_val=None, max_val=None, hide_value=False):
    sock = tree.interface.new_socket(name=name, in_out=in_out, socket_type=socket_type)
    if default is not None and hasattr(sock, 'default_value'):
        sock.default_value = default
    if min_val is not None and hasattr(sock, 'min_value'):
        sock.min_value = min_val
    if max_val is not None and hasattr(sock, 'max_value'):
        sock.max_value = max_val
    if hide_value and hasattr(sock, 'hide_value'):
        sock.hide_value = True
    return sock


def _math(tree, op, a=None, b=None, c=None, *, clamp=False, name=None, loc=(0, 0)):
    node = tree.nodes.new('ShaderNodeMath')
    node.operation = op
    node.use_clamp = clamp
    node.location = loc
    if name:
        node.name = node.label = name
    for idx, val in ((0, a), (1, b), (2, c)):
        if val is None:
            continue
        if isinstance(val, (int, float)):
            node.inputs[idx].default_value = float(val)
        else:
            tree.links.new(val, node.inputs[idx])
    return node.outputs['Value']


def _vmath(tree, op, a=None, b=None, *, name=None, loc=(0, 0)):
    node = tree.nodes.new('ShaderNodeVectorMath')
    node.operation = op
    node.location = loc
    if name:
        node.name = node.label = name
    if a is not None:
        tree.links.new(a, node.inputs[0])
    if b is not None:
        tree.links.new(b, node.inputs[1])
    return node.outputs['Value'] if op == 'DOT_PRODUCT' else node.outputs['Vector']


def _mix_float(tree, fac, a, b, *, clamp_factor=True, name=None, loc=(0, 0)):
    node = tree.nodes.new('ShaderNodeMix')
    node.data_type = 'FLOAT'
    node.clamp_factor = clamp_factor
    node.location = loc
    if name:
        node.name = node.label = name
    for ident, val in (('Factor_Float', fac), ('A_Float', a), ('B_Float', b)):
        sock = _by_id(node.inputs, ident)
        if isinstance(val, (int, float)):
            sock.default_value = float(val)
        else:
            tree.links.new(val, sock)
    return _by_id(node.outputs, 'Result_Float')


def _mix_rgba(tree, fac, a, b, *, blend='MIX', clamp_factor=True, clamp_result=False, name=None, loc=(0, 0)):
    node = tree.nodes.new('ShaderNodeMix')
    node.data_type = 'RGBA'
    node.blend_type = blend
    node.clamp_factor = clamp_factor
    node.clamp_result = clamp_result
    node.location = loc
    if name:
        node.name = node.label = name
    for ident, val in (('Factor_Float', fac), ('A_Color', a), ('B_Color', b)):
        sock = _by_id(node.inputs, ident)
        if isinstance(val, (int, float)):
            sock.default_value = float(val)
        elif isinstance(val, (tuple, list)):
            sock.default_value = tuple(val)
        else:
            tree.links.new(val, sock)
    return _by_id(node.outputs, 'Result_Color')


def _gray_color(tree, scalar_sock, *, loc=(0, 0)):
    comb = tree.nodes.new('ShaderNodeCombineColor')
    comb.location = loc
    for ch in ('Red', 'Green', 'Blue'):
        tree.links.new(scalar_sock, comb.inputs[ch])
    return comb.outputs['Color']


def _smoothstep_band(tree, val, thr, soft, *, min_soft=0.002, loc=(0, 0)):
    eff = _math(tree, 'MAXIMUM', soft, min_soft, loc=(loc[0] - 260, loc[1] - 80))
    lo = _math(tree, 'SUBTRACT', thr, eff, loc=(loc[0] - 120, loc[1] - 40))
    hi = _math(tree, 'ADD', thr, eff, loc=(loc[0] - 120, loc[1] - 140))
    mr = tree.nodes.new('ShaderNodeMapRange')
    mr.clamp = True
    mr.interpolation_type = 'SMOOTHSTEP'
    mr.location = loc
    mr.inputs['To Min'].default_value = 0.0
    mr.inputs['To Max'].default_value = 1.0
    tree.links.new(val, mr.inputs['Value'])
    tree.links.new(lo, mr.inputs['From Min'])
    tree.links.new(hi, mr.inputs['From Max'])
    return mr.outputs['Result']


def _group_matches_contract(ng):
    if ng is None or ng.bl_idname != 'ShaderNodeTree':
        return False
    if ng.get('angelo_npr_version') != NPR_GROUP_VERSION:
        return False
    in_names = {
        item.name for item in ng.interface.items_tree
        if getattr(item, 'item_type', None) == 'SOCKET' and item.in_out == 'INPUT'
    }
    return all(req in in_names for req in NPR_REQUIRED_INPUTS)


def _populate_npr_node_group(ng):
    """Build Blender 5.3 per-light NPR stylized shader network inside ``ng``."""
    ng.nodes.clear()
    _add_socket(ng, 'Base Color', 'INPUT', 'NodeSocketColor', (0.80, 0.52, 0.45, 1.0))
    _add_socket(ng, 'Shadow Color', 'INPUT', 'NodeSocketColor', (0.30, 0.18, 0.28, 1.0))
    _add_socket(ng, 'Shadow Floor', 'INPUT', 'NodeSocketFloat', 0.74, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'AO Factor', 'INPUT', 'NodeSocketFloat', 1.0, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Shadow Threshold', 'INPUT', 'NodeSocketFloat', 0.64, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Shadow Softness', 'INPUT', 'NodeSocketFloat', 0.035, min_val=0.0, max_val=0.5)
    _add_socket(ng, 'Midtone Threshold', 'INPUT', 'NodeSocketFloat', 0.80, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Midtone Strength', 'INPUT', 'NodeSocketFloat', 0.30, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Terminator Color', 'INPUT', 'NodeSocketColor', (0.78, 0.22, 0.12, 1.0))
    _add_socket(ng, 'Terminator Width', 'INPUT', 'NodeSocketFloat', 0.065, min_val=0.0, max_val=0.35)
    _add_socket(ng, 'Terminator Strength', 'INPUT', 'NodeSocketFloat', 0.36, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Cast Shadow Softness', 'INPUT', 'NodeSocketFloat', 0.04, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Cast Shadow Threshold', 'INPUT', 'NodeSocketFloat', 0.45, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Cast Shadow Crispness', 'INPUT', 'NodeSocketFloat', 0.85, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Specular Color', 'INPUT', 'NodeSocketColor', (1.0, 0.96, 0.92, 1.0))
    _add_socket(ng, 'Specular Strength', 'INPUT', 'NodeSocketFloat', 0.10, min_val=0.0, max_val=2.0)
    _add_socket(ng, 'Specular Roughness', 'INPUT', 'NodeSocketFloat', 0.38, min_val=0.02, max_val=1.0)
    _add_socket(ng, 'Specular Threshold', 'INPUT', 'NodeSocketFloat', 0.62, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Specular Softness', 'INPUT', 'NodeSocketFloat', 0.06, min_val=0.0, max_val=0.5)
    _add_socket(ng, 'Rim Color', 'INPUT', 'NodeSocketColor', (1.0, 0.96, 0.92, 1.0))
    _add_socket(ng, 'Rim Strength', 'INPUT', 'NodeSocketFloat', 0.28, min_val=0.0, max_val=5.0)
    _add_socket(ng, 'Rim Threshold', 'INPUT', 'NodeSocketFloat', 0.66, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Rim Softness', 'INPUT', 'NodeSocketFloat', 0.05, min_val=0.0, max_val=0.5)
    _add_socket(ng, 'Rim Light Gating', 'INPUT', 'NodeSocketFloat', 0.88, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Rim Ridge Guard', 'INPUT', 'NodeSocketFloat', 0.0, min_val=0.0, max_val=1.0)
    _add_socket(ng, 'Backlit Color', 'INPUT', 'NodeSocketColor', (1.0, 0.94, 0.96, 1.0))
    _add_socket(ng, 'Backlit Strength', 'INPUT', 'NodeSocketFloat', 0.0, min_val=0.0, max_val=2.0)
    _add_socket(ng, 'Normal', 'INPUT', 'NodeSocketVector', (0.0, 0.0, 0.0), hide_value=True)
    _add_socket(ng, 'Rim Normal', 'INPUT', 'NodeSocketVector', (0.0, 0.0, 0.0), hide_value=True)
    _add_socket(ng, 'Shader', 'OUTPUT', 'NodeSocketShader')

    g_in = ng.nodes.new('NodeGroupInput')
    g_in.location = (-1680, 0)
    g_out = ng.nodes.new('NodeGroupOutput')
    g_out.location = (1160, 0)

    # 1. Surface normal: fall back cleanly to Geometry.Normal when Normal input is unlinked (0, 0, 0).
    geom = ng.nodes.new('ShaderNodeNewGeometry')
    geom.name = geom.label = 'SurfaceGeom'
    geom.location = (-1440, 560)
    n_len2 = _vmath(ng, 'DOT_PRODUCT', g_in.outputs['Normal'], g_in.outputs['Normal'], loc=(-1440, 340))
    has_n = _math(ng, 'GREATER_THAN', n_len2, 1e-4, loc=(-1260, 340))
    n_mix = ng.nodes.new('ShaderNodeMix')
    n_mix.data_type = 'VECTOR'
    n_mix.clamp_factor = True
    n_mix.location = (-1080, 440)
    ng.links.new(has_n, _by_id(n_mix.inputs, 'Factor_Float'))
    ng.links.new(geom.outputs['Normal'], _by_id(n_mix.inputs, 'A_Vector'))
    ng.links.new(g_in.outputs['Normal'], _by_id(n_mix.inputs, 'B_Vector'))
    eff_n = _vmath(ng, 'NORMALIZE', _by_id(n_mix.outputs, 'Result_Vector'), name='EffectiveNormal', loc=(-900, 440))

    # 1b. Optional smooth Rim Normal (falls back cleanly to eff_n when unlinked or zero attribute!)
    rn_len2 = _vmath(ng, 'DOT_PRODUCT', g_in.outputs['Rim Normal'], g_in.outputs['Rim Normal'], loc=(-1440, 160))
    has_rn = _math(ng, 'GREATER_THAN', rn_len2, 1e-4, loc=(-1260, 160))
    rn_mix = ng.nodes.new('ShaderNodeMix')
    rn_mix.data_type = 'VECTOR'
    rn_mix.clamp_factor = True
    rn_mix.location = (-1080, 220)
    ng.links.new(has_rn, _by_id(rn_mix.inputs, 'Factor_Float'))
    ng.links.new(eff_n, _by_id(rn_mix.inputs, 'A_Vector'))
    ng.links.new(g_in.outputs['Rim Normal'], _by_id(rn_mix.inputs, 'B_Vector'))
    eff_rim_n = _vmath(ng, 'NORMALIZE', _by_id(rn_mix.outputs, 'Result_Vector'), name='EffectiveRimNormal', loc=(-900, 220))

    # 2. Non-lighting surface colors (strictly outside LightAccumulation's lighting zone).
    ao_col = _gray_color(ng, g_in.outputs['AO Factor'], loc=(-900, -560))
    lit_base = _mix_rgba(ng, 1.0, g_in.outputs['Base Color'], ao_col, blend='MULTIPLY',
                         clamp_result=True, name='BaseAO', loc=(-640, -480))
    sh_base = _mix_rgba(ng, 1.0, g_in.outputs['Shadow Color'], ao_col, blend='MULTIPLY',
                        clamp_result=True, name='ShadowAO', loc=(-640, -680))
    fl_col = _gray_color(ng, g_in.outputs['Shadow Floor'], loc=(-640, -860))
    sh_scaled = _mix_rgba(ng, 1.0, sh_base, fl_col, blend='MULTIPLY',
                          clamp_result=True, name='ShadowFloorScaled', loc=(-380, -720))
    diff_delta = _mix_rgba(ng, 1.0, lit_base, sh_scaled, blend='SUBTRACT',
                           clamp_result=True, name='DiffuseDelta', loc=(-120, -520))
    term_col = _mix_rgba(ng, 1.0, g_in.outputs['Terminator Color'], ao_col, blend='MULTIPLY',
                         clamp_result=True, name='TerminatorAO', loc=(-120, -760))

    # 3. Blender 5.3 per-light evaluation nodes (all outputs feed ONLY LightAccumulation * Light sockets).
    le_diff = ng.nodes.new('ShaderNodeLightEvaluation')
    le_diff.name = le_diff.label = 'LightEval'
    le_diff.mode = 'DIFFUSE'
    le_diff.location = (-720, 420)
    ng.links.new(eff_n, le_diff.inputs['Normal'])

    le_gloss = ng.nodes.new('ShaderNodeLightEvaluation')
    le_gloss.name = le_gloss.label = 'LightEvalGlossy'
    le_gloss.mode = 'GLOSSY'
    le_gloss.location = (-720, -80)
    ng.links.new(eff_n, le_gloss.inputs['Normal'])
    ng.links.new(g_in.outputs['Specular Roughness'], le_gloss.inputs['Roughness'])

    linfo = ng.nodes.new('ShaderNodeLightInfo')
    linfo.name = linfo.label = 'LightInfo'
    linfo.location = (-720, 140)

    sray = ng.nodes.new('ShaderNodeShadowRaycast')
    sray.name = sray.label = 'ShadowRaycast'
    sray.location = (-720, -300)
    ng.links.new(g_in.outputs['Cast Shadow Softness'], sray.inputs['Softness'])

    # 3a. Distance-normalized per-light intensity weight w in [0, 1] (Sun, Point, Spot, Area safe).
    dist2 = _math(ng, 'MAXIMUM', _math(ng, 'MULTIPLY', le_diff.outputs['Distance'], le_diff.outputs['Distance'],
                                       loc=(-480, 180)), 0.25, loc=(-320, 180))
    irr = _math(ng, 'DIVIDE', linfo.outputs['Power'], dist2, clamp=True, name='LightIrradiance', loc=(-160, 180))
    light_w = _math(ng, 'MULTIPLY', irr, le_diff.outputs['Mask'], clamp=True, name='LightWeight', loc=(20, 180))

    # 3b. Stylized crisp/soft cast shadow from ShadowRaycast.
    sh_bw = ng.nodes.new('ShaderNodeRGBToBW')
    sh_bw.location = (-500, -300)
    ng.links.new(sray.outputs['Color'], sh_bw.inputs['Color'])
    sh_step = _smoothstep_band(ng, sh_bw.outputs['Val'], g_in.outputs['Cast Shadow Threshold'], 0.04,
                               loc=(-200, -300))
    cast_vis = _mix_float(ng, g_in.outputs['Cast Shadow Crispness'], sh_bw.outputs['Val'], sh_step,
                          name='CastShadowVis', loc=(20, -300))

    # 3c. Half-Lambert per-light 2/3-band diffuse cel step.
    ndotl = _vmath(ng, 'DOT_PRODUCT', eff_n, le_diff.outputs['Direction'], name='NdotL', loc=(-480, 480))
    hl = _math(ng, 'MULTIPLY_ADD', ndotl, 0.5, 0.5, clamp=True, name='HalfLambert', loc=(-300, 480))
    lit_primary = _smoothstep_band(ng, hl, g_in.outputs['Shadow Threshold'], g_in.outputs['Shadow Softness'],
                                   loc=(20, 560))
    lit_mid = _smoothstep_band(ng, hl, g_in.outputs['Midtone Threshold'], g_in.outputs['Shadow Softness'],
                               loc=(20, 380))
    band_val = _mix_float(ng, g_in.outputs['Midtone Strength'], lit_primary, lit_mid,
                          name='CelBandMix', loc=(240, 480))
    diff_scalar = _math(ng, 'MULTIPLY', _math(ng, 'MULTIPLY', band_val, cast_vis, loc=(400, 440)),
                        light_w, clamp=True, name='DiffuseScalar', loc=(540, 440))
    diff_light = _mix_rgba(ng, 1.0, _gray_color(ng, diff_scalar, loc=(540, 300)), linfo.outputs['Color'],
                           blend='MULTIPLY', clamp_result=False, name='DiffuseLightColor', loc=(700, 380))

    # 3d. Warm shadow-terminator subsurface scatter ribbon (hugged to the shadow side) -> Transmission Light.
    t_center = _math(ng, 'SUBTRACT', g_in.outputs['Shadow Threshold'], 0.015, clamp=True, loc=(-120, 740))
    t_dist = _math(ng, 'ABSOLUTE', _math(ng, 'SUBTRACT', hl, t_center, loc=(20, 740)),
                   loc=(160, 740))
    t_w = _math(ng, 'MAXIMUM', g_in.outputs['Terminator Width'], 0.004, loc=(160, 860))
    t_active = _math(ng, 'GREATER_THAN', g_in.outputs['Terminator Width'], 1e-4, loc=(320, 860))
    t_mr = ng.nodes.new('ShaderNodeMapRange')
    t_mr.clamp = True
    t_mr.interpolation_type = 'SMOOTHSTEP'
    t_mr.location = (320, 720)
    t_mr.inputs['From Min'].default_value = 0.0
    t_mr.inputs['To Min'].default_value = 1.0
    t_mr.inputs['To Max'].default_value = 0.0
    ng.links.new(t_dist, t_mr.inputs['Value'])
    ng.links.new(t_w, t_mr.inputs['From Max'])
    t_str = _math(ng, 'MULTIPLY', _math(ng, 'MULTIPLY', t_mr.outputs['Result'], t_active, loc=(480, 760)),
                  g_in.outputs['Terminator Strength'], clamp=True, loc=(600, 760))
    t_scalar = _math(ng, 'MULTIPLY', _math(ng, 'MULTIPLY', t_str, cast_vis, loc=(600, 620)),
                     light_w, clamp=True, loc=(700, 620))
    term_light = _mix_rgba(ng, 1.0, _gray_color(ng, t_scalar, loc=(700, 520)), linfo.outputs['Color'],
                           blend='MULTIPLY', clamp_result=False, name='TerminatorLight', loc=(820, 560))

    # 3e. Stylized per-light LTC glossy specular + light-gated directional Fresnel rim -> Glossy Light.
    spec_raw = _math(ng, 'MAXIMUM', _math(ng, 'MULTIPLY', le_gloss.outputs['Factor'], dist2, loc=(-320, -80)),
                     0.0, loc=(-160, -80))
    spec_norm = _math(ng, 'DIVIDE', spec_raw, _math(ng, 'ADD', spec_raw, 0.5, loc=(-160, -180)),
                      clamp=True, name='SpecNorm', loc=(20, -80))
    spec_step = _smoothstep_band(ng, spec_norm, g_in.outputs['Specular Threshold'], g_in.outputs['Specular Softness'],
                                 loc=(240, -80))
    spec_fac = _math(ng, 'MULTIPLY',
                     _math(ng, 'MULTIPLY', _math(ng, 'MULTIPLY', spec_step, cast_vis, loc=(400, -80)),
                           light_w, loc=(520, -80)),
                     g_in.outputs['Specular Strength'], clamp=False, loc=(640, -80))
    spec_rgb = _mix_rgba(ng, 1.0, g_in.outputs['Specular Color'], _gray_color(ng, spec_fac, loc=(520, -180)),
                         blend='MULTIPLY', clamp_result=False, name='SpecularRGB', loc=(760, -100))

    ndotv = _math(ng, 'MAXIMUM', _vmath(ng, 'DOT_PRODUCT', eff_rim_n, geom.outputs['Incoming'], loc=(-480, -440)),
                  0.0, loc=(-320, -440))
    fresnel = _math(ng, 'SUBTRACT', 1.0, ndotv, clamp=True, loc=(-160, -440))
    # Ridge guard: attenuate sharp thin-edge Fresnel spikes where the effective rim normal diverges steeply from True Normal
    n_vs_true = _math(ng, 'MAXIMUM', _vmath(ng, 'DOT_PRODUCT', eff_rim_n, geom.outputs['True Normal'],
                                            loc=(-480, -600)), 0.0, loc=(-320, -600))
    ridge_mr = ng.nodes.new('ShaderNodeMapRange')
    ridge_mr.clamp = True
    ridge_mr.interpolation_type = 'SMOOTHSTEP'
    ridge_mr.location = (-160, -600)
    ridge_mr.inputs['From Min'].default_value = 0.25
    ridge_mr.inputs['From Max'].default_value = 0.78
    ridge_mr.inputs['To Min'].default_value = 0.20
    ridge_mr.inputs['To Max'].default_value = 1.0
    ng.links.new(n_vs_true, ridge_mr.inputs['Value'])
    ridge_att = _mix_float(ng, g_in.outputs['Rim Ridge Guard'], 1.0, ridge_mr.outputs['Result'],
                           name='RimRidgeAtten', loc=(40, -600))

    rim_step = _smoothstep_band(ng, fresnel, g_in.outputs['Rim Threshold'], g_in.outputs['Rim Softness'],
                                loc=(240, -340))
    rim_dir_mr = ng.nodes.new('ShaderNodeMapRange')
    rim_dir_mr.clamp = True
    rim_dir_mr.interpolation_type = 'SMOOTHSTEP'
    rim_dir_mr.location = (20, -460)
    rim_dir_mr.inputs['From Min'].default_value = -0.15
    rim_dir_mr.inputs['From Max'].default_value = 0.35
    rim_dir_mr.inputs['To Min'].default_value = 0.0
    rim_dir_mr.inputs['To Max'].default_value = 1.0
    ng.links.new(ndotl, rim_dir_mr.inputs['Value'])
    rim_gate = _mix_float(ng, g_in.outputs['Rim Light Gating'], 1.0,
                          _math(ng, 'MULTIPLY', rim_dir_mr.outputs['Result'], cast_vis, loc=(180, -460)),
                          name='RimLightGate', loc=(360, -420))
    rim_fac = _math(ng, 'MULTIPLY',
                    _math(ng, 'MULTIPLY', _math(ng, 'MULTIPLY', _math(ng, 'MULTIPLY', rim_step, ridge_att, loc=(420, -340)),
                                                rim_gate, loc=(500, -340)),
                          light_w, loc=(580, -340)),
                    g_in.outputs['Rim Strength'], clamp=False, loc=(680, -340))
    rim_rgb = _mix_rgba(ng, 1.0, g_in.outputs['Rim Color'], _gray_color(ng, rim_fac, loc=(580, -440)),
                        blend='MULTIPLY', clamp_result=False, name='RimRGB', loc=(760, -340))

    # 3f. Backlit translucent scatter (forward-scatter wrap along backlit silhouettes -> Transmission Light)
    neg_ldir = _vmath(ng, 'SCALE', le_diff.outputs['Direction'], loc=(-480, 920))
    neg_ldir.node.inputs['Scale'].default_value = -1.0
    back_dot = _math(ng, 'MULTIPLY_ADD', _vmath(ng, 'DOT_PRODUCT', neg_ldir, geom.outputs['Incoming'], loc=(-300, 920)),
                     0.5, 0.5, clamp=True, loc=(-120, 920))
    back_pow = _math(ng, 'POWER', back_dot, 2.5, clamp=True, loc=(60, 920))
    back_fres = _math(ng, 'MULTIPLY', back_pow, _math(ng, 'POWER', fresnel, 1.4, clamp=True, loc=(60, 820)),
                      clamp=True, loc=(240, 920))
    back_vis = _math(ng, 'MULTIPLY', back_fres, cast_vis, clamp=True, loc=(330, 920))
    back_scalar = _math(ng, 'MULTIPLY', _math(ng, 'MULTIPLY', back_vis, light_w, loc=(440, 920)),
                        g_in.outputs['Backlit Strength'], clamp=False, name='BacklitScalar', loc=(580, 920))
    back_tint = _mix_rgba(ng, 1.0, g_in.outputs['Backlit Color'], _gray_color(ng, back_scalar, loc=(580, 820)),
                          blend='MULTIPLY', clamp_result=False, loc=(720, 860))
    back_light = _mix_rgba(ng, 1.0, back_tint, linfo.outputs['Color'], blend='MULTIPLY',
                           clamp_result=False, name='BacklitLight', loc=(840, 860))

    term_weighted = _mix_rgba(ng, 1.0, term_light, term_col, blend='MULTIPLY',
                              clamp_result=False, name='TermWeighted', loc=(820, 420))
    trans_sum = _mix_rgba(ng, 1.0, term_weighted, back_light, blend='ADD',
                          clamp_result=False, name='TransmissionSum', loc=(940, 560))

    gloss_sum = _mix_rgba(ng, 1.0, spec_rgb, rim_rgb, blend='ADD', clamp_result=False, loc=(880, -200))
    gloss_light = _mix_rgba(ng, 1.0, gloss_sum, linfo.outputs['Color'], blend='MULTIPLY',
                            clamp_result=False, name='GlossyLightColor', loc=(980, -140))

    # 4. LightAccumulation + calibrated ShadowFill -> Group Output.
    acc = ng.nodes.new('ShaderNodeLightAccumulation')
    acc.name = acc.label = 'LightAccum'
    acc.location = (880, 180)
    acc.inputs['Glossy Color'].default_value = (1.0, 1.0, 1.0, 1.0)
    acc.inputs['Transmission Color'].default_value = (1.0, 1.0, 1.0, 1.0)
    ng.links.new(diff_light, acc.inputs['Diffuse Light'])
    ng.links.new(diff_delta, acc.inputs['Diffuse Color'])
    ng.links.new(gloss_light, acc.inputs['Glossy Light'])
    ng.links.new(trans_sum, acc.inputs['Transmission Light'])

    sh_fill = ng.nodes.new('ShaderNodeEmission')
    sh_fill.name = sh_fill.label = 'ShadowFill'
    sh_fill.location = (880, -420)
    ng.links.new(sh_base, sh_fill.inputs['Color'])
    ng.links.new(g_in.outputs['Shadow Floor'], sh_fill.inputs['Strength'])

    add_sh = ng.nodes.new('ShaderNodeAddShader')
    add_sh.name = add_sh.label = 'NprShadowAdd'
    add_sh.location = (1020, 60)
    ng.links.new(acc.outputs['Shader'], add_sh.inputs[0])
    ng.links.new(sh_fill.outputs['Emission'], add_sh.inputs[1])
    ng.links.new(add_sh.outputs['Shader'], g_out.inputs['Shader'])

    ng['angelo_npr_version'] = NPR_GROUP_VERSION


def get_or_create_npr_node_group(context=None, group_name=NPR_GROUP_NAME):
    """Return a validated ``AngeloNPRStylized`` ShaderNodeTree honoring staging ownership.

    Inside a staged action context (``context.owned_ids`` present), only reuses a
    node group already owned by the stage — never borrows or mutates an unowned
    live group. Outside staging, reuses an intact matching group by name if present.
    """
    import bpy

    owned = getattr(context, 'owned_ids', None) if context is not None else None
    if owned is not None:
        for blk in owned:
            if getattr(blk, 'bl_idname', None) == 'ShaderNodeTree' and _group_matches_contract(blk):
                return blk
    else:
        existing = bpy.data.node_groups.get(group_name)
        if _group_matches_contract(existing):
            return existing
        if existing is not None:
            existing.name = f'{group_name}_v1_legacy'

    ng = bpy.data.node_groups.new(group_name, 'ShaderNodeTree')
    if context is not None and hasattr(context, 'track_id'):
        context.track_id(ng)
    elif owned is not None:
        owned.add(ng)
    _populate_npr_node_group(ng)
    return ng


def instantiate_npr_group(tree, context=None, *, values=None, links=None,
                          location=(260, 140), name=NPR_GROUP_NAME):
    """Add an ``AngeloNPRStylized`` ``ShaderNodeGroup`` to ``tree`` with inputs wired."""
    ng = get_or_create_npr_node_group(context)
    gnode = tree.nodes.new('ShaderNodeGroup')
    gnode.node_tree = ng
    gnode.name = gnode.label = name
    gnode.location = location
    gnode[NPR_GROUP_TAG] = True
    for key, val in (values or {}).items():
        if key in gnode.inputs and val is not None:
            gnode.inputs[key].default_value = tuple(val) if isinstance(val, (list, tuple)) else float(val)
    for key, src_sock in (links or {}).items():
        if key in gnode.inputs and src_sock is not None:
            tree.links.new(src_sock, gnode.inputs[key])
    return gnode


def wire_smooth_rim_normal(tree, npr_group, *, attr_name=SMOOTH_RIM_NORMAL_ATTR, loc=(-60, -120)):
    """Wire optional ``angelo_smooth_normal`` (OBJECT -> WORLD) into ``Rim Normal`` for ridge-safe rim lighting.

    When the mesh has no ``angelo_smooth_normal`` attribute, Blender evaluates ``Attribute.Vector`` as
    ``(0, 0, 0)`` and ``AngeloNPRStylized`` transparently falls back to ``EffectiveNormal``.
    """
    if npr_group is None or 'Rim Normal' not in npr_group.inputs:
        return None
    attr = tree.nodes.new('ShaderNodeAttribute')
    attr.name = attr.label = 'SmoothRimNormalAttr'
    attr.attribute_name = str(attr_name)
    attr.location = (loc[0] - 240, loc[1])
    vt = tree.nodes.new('ShaderNodeVectorTransform')
    vt.name = vt.label = 'SmoothRimToWorld'
    vt.vector_type = 'NORMAL'
    vt.convert_from = 'OBJECT'
    vt.convert_to = 'WORLD'
    vt.location = (loc[0] - 40, loc[1])
    tree.links.new(attr.outputs['Vector'], vt.inputs['Vector'])
    tree.links.new(vt.outputs['Vector'], npr_group.inputs['Rim Normal'])
    return vt


def wire_dual_outputs(tree, eevee_shader, cycles_shader, *, x=640, y=0):
    """Create paired EEVEE (5.3 NPR) and CYCLES (fallback) Material Output nodes."""
    out_cycles = tree.nodes.new('ShaderNodeOutputMaterial')
    out_cycles.name = out_cycles.label = 'Material Output (Cycles)'
    out_cycles.target = 'CYCLES'
    out_cycles.location = (x, y - 160)
    tree.links.new(cycles_shader, out_cycles.inputs['Surface'])

    out_eevee = tree.nodes.new('ShaderNodeOutputMaterial')
    out_eevee.name = out_eevee.label = 'Material Output (EEVEE)'
    out_eevee.target = 'EEVEE'
    out_eevee.is_active_output = True
    out_eevee.location = (x, y + 120)
    tree.links.new(eevee_shader, out_eevee.inputs['Surface'])
    return out_eevee, out_cycles
