# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural Blender 5.3 EEVEE+Cycles anime character shaders (eyes, hair, skin, fabric).

All perceptual sRGB palette inputs are decoded to scene-linear via ``srgb_to_linear_rgba``
before wiring into shader sockets so colors stay warm, saturated, and consistent under BOTH
Blender's default ``AgX`` view transform and ``Standard`` across Cycles and EEVEE Next.
Every builder calls ``material_display_sync.sync(..., CREATED)`` for Solid-view parity.
"""

import bpy

from . import material_display_sync
from .action_anime_shaders import _by_id, _ensure_node_tree
from .action_node_graphs import configure_color_ramp
from .anime_char_hair_shader import (
    _hair_band_mask,  # noqa: F401
    build_stylized_hair_highlight_material as _build_stylized_hair_highlight,
)
from .anime_npr_shader_group import (
    NPR_GROUP_NAME,
    default_terminator_linear,
    hl_threshold_from_toon_size,
    instantiate_npr_group,
    wire_dual_outputs,
)


def srgb_to_linear_channel(val):
    """IEC 61966-2-1 sRGB-to-scene-linear transfer for a single normalized channel."""
    c = max(0.0, min(1.0, float(val)))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def srgb_to_linear_rgba(rgba):
    """Convert perceptual sRGB RGBA tuple/list into scene-linear RGBA for Blender sockets."""
    r = srgb_to_linear_channel(rgba[0])
    g = srgb_to_linear_channel(rgba[1])
    b = srgb_to_linear_channel(rgba[2])
    a = float(rgba[3]) if len(rgba) > 3 else 1.0
    return (r, g, b, a)


def default_anime_shadow_srgb(base_srgb):
    """Derive a clean cool-shifted anime shadow color in perceptual sRGB space."""
    r, g, b = float(base_srgb[0]), float(base_srgb[1]), float(base_srgb[2])
    a = float(base_srgb[3]) if len(base_srgb) > 3 else 1.0
    return [max(0.0, r * 0.66), max(0.0, g * 0.60), min(1.0, b * 0.72 + 0.035), a]


def build_flat_emissive_material(context, name, color, strength=0.90):
    """Unlit linear-decoded emissive material (lashes, brows, mouth line, accents)."""
    mat = bpy.data.materials.new(name)
    if context is not None and hasattr(context, 'track_id'):
        context.track_id(mat)
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()
    emit = tree.nodes.new('ShaderNodeEmission')
    emit.inputs['Color'].default_value = srgb_to_linear_rgba(color)
    emit.inputs['Strength'].default_value = float(strength)
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(emit.outputs['Emission'], out.inputs['Surface'])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def build_toon_material(context, name, base_color, shadow_color=None, rim_color=None,
                        rim_strength=0.16, shadow_size=0.60, shadow_smooth=0.05, fill_strength=0.72):
    """Energy-conserving EEVEE + Cycles anime cel/toon material calibrated for AgX & Standard.

    Splits output cleanly into a shadow emission floor (``shadow_fill``) plus a delta-lit
    ``ShaderNodeBsdfToon`` carrying only ``max(0, base_lin - shadow_fill)`` so lit surfaces
    stay cleanly below 1.0 linear (zero ``#FFFFFF`` blowout in Standard, zero gray wash in AgX)
    and match ``FaceSDF`` across the chin-to-neck transition.
    """
    mat = bpy.data.materials.new(name)
    if context is not None and hasattr(context, 'track_id'):
        context.track_id(mat)
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()

    base_lin = srgb_to_linear_rgba(base_color)
    sh_srgb = list(shadow_color) if shadow_color is not None else default_anime_shadow_srgb(base_color)
    sh_lin = srgb_to_linear_rgba(sh_srgb)
    # Clamp shadow emission floor so shadow stays visibly distinct and lit delta remains positive.
    sh_emit = max(0.32, min(0.86, float(fill_strength)))
    lit_target = 0.90
    delta_col = (
        max(0.015, min(1.0, (base_lin[0] * lit_target - sh_lin[0] * sh_emit) * 1.05)),
        max(0.015, min(1.0, (base_lin[1] * lit_target - sh_lin[1] * sh_emit) * 1.05)),
        max(0.015, min(1.0, (base_lin[2] * lit_target - sh_lin[2] * sh_emit) * 1.05)),
        base_lin[3],
    )

    toon = tree.nodes.new('ShaderNodeBsdfToon')
    toon.component = 'DIFFUSE'
    toon.inputs['Color'].default_value = delta_col
    toon.inputs['Size'].default_value = float(shadow_size)
    toon.inputs['Smooth'].default_value = float(shadow_smooth)

    fill = tree.nodes.new('ShaderNodeEmission')
    fill.inputs['Color'].default_value = sh_lin
    fill.inputs['Strength'].default_value = sh_emit

    add_sh = tree.nodes.new('ShaderNodeAddShader')
    tree.links.new(toon.outputs['BSDF'], add_sh.inputs[0])
    tree.links.new(fill.outputs['Emission'], add_sh.inputs[1])
    cur = add_sh.outputs['Shader']

    rim_lin = srgb_to_linear_rgba(rim_color or [1.0, 0.96, 0.92, 1.0])
    if float(rim_strength) > 1e-4:
        lw = tree.nodes.new('ShaderNodeLayerWeight')
        lw.inputs['Blend'].default_value = 0.42
        mr = tree.nodes.new('ShaderNodeMapRange')
        mr.clamp = True
        mr.interpolation_type = 'SMOOTHSTEP'
        mr.inputs['From Min'].default_value = 0.68
        mr.inputs['From Max'].default_value = 0.90
        mr.inputs['To Min'].default_value = 0.0
        mr.inputs['To Max'].default_value = min(0.32, float(rim_strength) * 0.45)
        tree.links.new(lw.outputs['Facing'], mr.inputs['Value'])
        rim_e = tree.nodes.new('ShaderNodeEmission')
        rim_e.inputs['Color'].default_value = rim_lin
        tree.links.new(mr.outputs['Result'], rim_e.inputs['Strength'])
        add_r = tree.nodes.new('ShaderNodeAddShader')
        tree.links.new(cur, add_r.inputs[0])
        tree.links.new(rim_e.outputs['Emission'], add_r.inputs[1])
        cur = add_r.outputs['Shader']

    # EEVEE output: Blender 5.3 per-light AngeloNPRStylized node group with terminator SSS, glossy & directional rim.
    hl_thr = hl_threshold_from_toon_size(shadow_size)
    spec_col = (
        min(1.0, base_lin[0] * 0.65 + 0.35),
        min(1.0, base_lin[1] * 0.65 + 0.35),
        min(1.0, base_lin[2] * 0.65 + 0.35),
        1.0,
    )
    npr = instantiate_npr_group(
        tree, context,
        values={
            'Base Color': base_lin,
            'Shadow Color': sh_lin,
            'Shadow Floor': sh_emit,
            'AO Factor': 1.0,
            'Shadow Threshold': hl_thr,
            'Shadow Softness': max(0.025, float(shadow_smooth) * 0.85),
            'Midtone Threshold': min(0.92, hl_thr + 0.14),
            'Midtone Strength': 0.26,
            'Terminator Color': default_terminator_linear(base_lin, sh_lin),
            'Terminator Width': 0.065,
            'Terminator Strength': 0.38,
            'Cast Shadow Softness': 0.04,
            'Cast Shadow Threshold': 0.45,
            'Cast Shadow Crispness': 0.85,
            'Specular Color': spec_col,
            'Specular Strength': 0.06,
            'Specular Roughness': 0.42,
            'Specular Threshold': 0.64,
            'Specular Softness': 0.07,
            'Rim Color': rim_lin,
            'Rim Strength': min(0.65, max(0.0, float(rim_strength) * 1.45)),
            'Rim Threshold': 0.66,
            'Rim Softness': 0.05,
            'Rim Light Gating': 0.88,
        },
        location=(220, 260),
        name=NPR_GROUP_NAME,
    )
    wire_dual_outputs(tree, npr.outputs['Shader'], cur, x=640, y=40)
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def build_sclera_material(context, name, sclera_color):
    """Anime sclera with soft cool lavender upper-eyelid cast shadow band (EEVEE + Cycles)."""
    mat = bpy.data.materials.new(name)
    if context is not None and hasattr(context, 'track_id'):
        context.track_id(mat)
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()
    tc = tree.nodes.new('ShaderNodeTexCoord')
    sep = tree.nodes.new('ShaderNodeSeparateXYZ')
    ramp = tree.nodes.new('ShaderNodeValToRGB')
    r, g, b, a = sclera_color
    lit_lin = srgb_to_linear_rgba(sclera_color)
    mid_sh = srgb_to_linear_rgba([r * 0.84, g * 0.85, min(1.0, b * 0.93), float(a)])
    top_sh = srgb_to_linear_rgba([r * 0.68, g * 0.70, min(1.0, b * 0.84), float(a)])
    configure_color_ramp(ramp, 'LINEAR', 'RGB', [
        [0.0, list(lit_lin)], [0.58, list(lit_lin)], [0.76, list(mid_sh)], [0.90, list(top_sh)], [1.0, list(top_sh)],
    ])
    emit = tree.nodes.new('ShaderNodeEmission')
    emit.inputs['Strength'].default_value = 0.90
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(tc.outputs['UV'], sep.inputs['Vector'])
    tree.links.new(sep.outputs['Y'], ramp.inputs['Fac'])
    tree.links.new(ramp.outputs['Color'], emit.inputs['Color'])
    tree.links.new(emit.outputs['Emission'], out.inputs['Surface'])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def _circle_mask(tree, sep_u, sep_v, cu, cv, ru, rv, edge=0.16):
    du = tree.nodes.new('ShaderNodeMath')
    du.operation = 'SUBTRACT'
    du.inputs[1].default_value = cu
    tree.links.new(sep_u, du.inputs[0])
    su = tree.nodes.new('ShaderNodeMath')
    su.operation = 'DIVIDE'
    su.inputs[1].default_value = max(ru, 1e-4)
    tree.links.new(du.outputs['Value'], su.inputs[0])
    su2 = tree.nodes.new('ShaderNodeMath')
    su2.operation = 'MULTIPLY'
    tree.links.new(su.outputs['Value'], su2.inputs[0])
    tree.links.new(su.outputs['Value'], su2.inputs[1])

    dv = tree.nodes.new('ShaderNodeMath')
    dv.operation = 'SUBTRACT'
    dv.inputs[1].default_value = cv
    tree.links.new(sep_v, dv.inputs[0])
    sv = tree.nodes.new('ShaderNodeMath')
    sv.operation = 'DIVIDE'
    sv.inputs[1].default_value = max(rv, 1e-4)
    tree.links.new(dv.outputs['Value'], sv.inputs[0])
    sv2 = tree.nodes.new('ShaderNodeMath')
    sv2.operation = 'MULTIPLY'
    tree.links.new(sv.outputs['Value'], sv2.inputs[0])
    tree.links.new(sv.outputs['Value'], sv2.inputs[1])

    r2 = tree.nodes.new('ShaderNodeMath')
    r2.operation = 'ADD'
    tree.links.new(su2.outputs['Value'], r2.inputs[0])
    tree.links.new(sv2.outputs['Value'], r2.inputs[1])

    mr = tree.nodes.new('ShaderNodeMapRange')
    mr.clamp = True
    mr.interpolation_type = 'SMOOTHSTEP'
    mr.inputs['From Min'].default_value = 1.0 - edge
    mr.inputs['From Max'].default_value = 1.0 + edge
    mr.inputs['To Min'].default_value = 1.0
    mr.inputs['To Max'].default_value = 0.0
    tree.links.new(r2.outputs['Value'], mr.inputs['Value'])
    return mr.outputs['Result']


def _max_masks(tree, a, b, clamp=False):
    node = tree.nodes.new('ShaderNodeMath')
    node.operation = 'MAXIMUM'
    node.use_clamp = clamp
    tree.links.new(a, node.inputs[0])
    tree.links.new(b, node.inputs[1])
    return node.outputs['Value']


def _radial_iris_spokes(tree, u_s, v_s):
    """Subtle radial anime iris fiber modulation centered at (0.5, 0.5)."""
    du = tree.nodes.new('ShaderNodeMath')
    du.operation = 'SUBTRACT'
    du.inputs[1].default_value = 0.5
    tree.links.new(u_s, du.inputs[0])
    dv = tree.nodes.new('ShaderNodeMath')
    dv.operation = 'SUBTRACT'
    dv.inputs[1].default_value = 0.5
    tree.links.new(v_s, dv.inputs[0])
    ang = tree.nodes.new('ShaderNodeMath')
    ang.operation = 'ARCTAN2'
    tree.links.new(dv.outputs['Value'], ang.inputs[0])
    tree.links.new(du.outputs['Value'], ang.inputs[1])
    freq = tree.nodes.new('ShaderNodeMath')
    freq.operation = 'MULTIPLY'
    freq.inputs[1].default_value = 24.0
    tree.links.new(ang.outputs['Value'], freq.inputs[0])
    wave = tree.nodes.new('ShaderNodeMath')
    wave.operation = 'SINE'
    tree.links.new(freq.outputs['Value'], wave.inputs[0])
    mr = tree.nodes.new('ShaderNodeMapRange')
    mr.clamp = True
    mr.inputs['From Min'].default_value = -1.0
    mr.inputs['From Max'].default_value = 1.0
    mr.inputs['To Min'].default_value = 0.0
    mr.inputs['To Max'].default_value = 0.16
    tree.links.new(wave.outputs['Value'], mr.inputs['Value'])
    return mr.outputs['Result']


def build_iris_material(context, name, params):
    """Procedural Blender 5.3 anime iris shader: limbal ring, radial spokes, jewel crescent, pupil & catchlights."""
    mat = bpy.data.materials.new(name)
    if context is not None and hasattr(context, 'track_id'):
        context.track_id(mat)
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()

    iris_s = list(params['iris_color'])
    sec_s = list(params['iris_secondary_color'])
    iris_lin = list(srgb_to_linear_rgba(iris_s))
    sec_lin = list(srgb_to_linear_rgba(sec_s))
    deep_top = list(srgb_to_linear_rgba([iris_s[0] * 0.24, iris_s[1] * 0.22, iris_s[2] * 0.34, 1.0]))
    dark_top = list(srgb_to_linear_rgba([iris_s[0] * 0.45, iris_s[1] * 0.44, iris_s[2] * 0.56, 1.0]))
    pupil_col = list(srgb_to_linear_rgba([iris_s[0] * 0.16, iris_s[1] * 0.14, iris_s[2] * 0.24, 1.0]))
    limbal_col = list(srgb_to_linear_rgba([iris_s[0] * 0.26, iris_s[1] * 0.24, iris_s[2] * 0.38, 1.0]))
    glow_bot = list(srgb_to_linear_rgba([min(1.0, sec_s[0] * 1.10 + 0.08), min(1.0, sec_s[1] * 1.10 + 0.08),
                                         min(1.0, sec_s[2] * 1.08 + 0.08), 1.0]))

    tc = tree.nodes.new('ShaderNodeTexCoord')
    sep = tree.nodes.new('ShaderNodeSeparateXYZ')
    tree.links.new(tc.outputs['UV'], sep.inputs['Vector'])
    u_s, v_s = sep.outputs['X'], sep.outputs['Y']

    v_ramp = tree.nodes.new('ShaderNodeValToRGB')
    configure_color_ramp(v_ramp, 'LINEAR', 'RGB', [
        [0.05, iris_lin], [0.20, glow_bot], [0.36, sec_lin], [0.50, iris_lin],
        [0.64, dark_top], [0.78, deep_top], [1.0, deep_top],
    ])
    tree.links.new(v_s, v_ramp.inputs['Fac'])

    spoke_fac = _radial_iris_spokes(tree, u_s, v_s)
    spoke_mix = tree.nodes.new('ShaderNodeMix')
    spoke_mix.data_type = 'RGBA'
    spoke_mix.blend_type = 'ADD'
    spoke_mix.clamp_factor = True
    spoke_mix.clamp_result = True
    tree.links.new(spoke_fac, _by_id(spoke_mix.inputs, 'Factor_Float'))
    tree.links.new(v_ramp.outputs['Color'], _by_id(spoke_mix.inputs, 'A_Color'))
    _by_id(spoke_mix.inputs, 'B_Color').default_value = sec_lin

    inner_mask = _circle_mask(tree, u_s, v_s, 0.5, 0.5, 0.43, 0.44, edge=0.14)
    limbal_mix = tree.nodes.new('ShaderNodeMix')
    limbal_mix.data_type = 'RGBA'
    limbal_mix.clamp_factor = True
    tree.links.new(inner_mask, _by_id(limbal_mix.inputs, 'Factor_Float'))
    _by_id(limbal_mix.inputs, 'A_Color').default_value = limbal_col
    tree.links.new(_by_id(spoke_mix.outputs, 'Result_Color'), _by_id(limbal_mix.inputs, 'B_Color'))

    pupil_mask = _circle_mask(tree, u_s, v_s, 0.5, 0.52, 0.14, 0.19, edge=0.18)
    pupil_mix = tree.nodes.new('ShaderNodeMix')
    pupil_mix.data_type = 'RGBA'
    pupil_mix.clamp_factor = True
    tree.links.new(pupil_mask, _by_id(pupil_mix.inputs, 'Factor_Float'))
    tree.links.new(_by_id(limbal_mix.outputs, 'Result_Color'), _by_id(pupil_mix.inputs, 'A_Color'))
    _by_id(pupil_mix.inputs, 'B_Color').default_value = pupil_col

    # Consistent light-side catchlights across BOTH eyes (UV U is unmirrored in anime_char_eyes.py).
    hl_style = params['highlight_style']
    hl_mask = _circle_mask(tree, u_s, v_s, 0.65, 0.68, 0.105, 0.105, edge=0.18)
    if hl_style == 'DUAL':
        hl_mask = _max_masks(tree, hl_mask, _circle_mask(tree, u_s, v_s, 0.32, 0.34, 0.055, 0.055, edge=0.20), True)
    elif hl_style == 'STAR':
        star = _max_masks(tree, _circle_mask(tree, u_s, v_s, 0.65, 0.66, 0.15, 0.038, 0.20),
                          _circle_mask(tree, u_s, v_s, 0.65, 0.66, 0.038, 0.15, 0.20))
        hl_mask = _max_masks(tree, star, _circle_mask(tree, u_s, v_s, 0.32, 0.34, 0.05, 0.05, 0.20), True)
    elif hl_style == 'HEART':
        lobes = _max_masks(tree, _circle_mask(tree, u_s, v_s, 0.61, 0.69, 0.072, 0.072, 0.20),
                           _circle_mask(tree, u_s, v_s, 0.70, 0.69, 0.072, 0.072, 0.20))
        hl_mask = _max_masks(tree, lobes, _circle_mask(tree, u_s, v_s, 0.655, 0.61, 0.068, 0.078, 0.20), True)

    hl_mix = tree.nodes.new('ShaderNodeMix')
    hl_mix.data_type = 'RGBA'
    hl_mix.clamp_factor = True
    tree.links.new(hl_mask, _by_id(hl_mix.inputs, 'Factor_Float'))
    tree.links.new(_by_id(pupil_mix.outputs, 'Result_Color'), _by_id(hl_mix.inputs, 'A_Color'))
    _by_id(hl_mix.inputs, 'B_Color').default_value = (1.0, 1.0, 1.0, 1.0)

    emit = tree.nodes.new('ShaderNodeEmission')
    emit.inputs['Strength'].default_value = 0.94
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(_by_id(hl_mix.outputs, 'Result_Color'), emit.inputs['Color'])
    tree.links.new(emit.outputs['Emission'], out.inputs['Surface'])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def build_stylized_hair_highlight_material(context, name, params):
    """EEVEE Next + Cycles anime hair shader with organic anisotropic shadow-masked angel-ring highlights."""
    return _build_stylized_hair_highlight(context, name, params, srgb_to_linear_rgba=srgb_to_linear_rgba)


def build_hair_material(context, name, params):
    """Unified procedural Blender 5.3 anime hair shader routing through stylized anisotropic angel-ring."""
    merged = dict(params)
    merged.setdefault('highlight_strength', float(params.get('angel_ring_strength', 0.65)))
    merged.setdefault('band_height', 0.26)
    merged.setdefault('band_width', 0.11)
    merged.setdefault('comb_breakup', 0.36)
    merged.setdefault('comb_frequency', 14.0)
    merged.setdefault('view_tilt', 0.20)
    merged.setdefault('secondary_strength', 0.18)
    return build_stylized_hair_highlight_material(context, name, merged)


def build_hair_tie_material(context, name, params):
    base = list(params['hair_color'])
    accent = [min(1.0, 0.90 - 0.28 * base[0]), min(1.0, 0.24 + 0.28 * base[1]), min(1.0, 0.32 + 0.20 * base[2]), 1.0]
    return build_toon_material(context, name, accent, rim_strength=0.14)
