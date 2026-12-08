# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural Blender 5.3 EEVEE+Cycles anime character shaders (eyes, hair, skin, fabric).

Every builder calls ``material_display_sync.sync(..., CREATED)`` so Workbench/Solid view
matches the rendered shader palette, and uses only nodes compatible with both EEVEE Next and Cycles.
"""

import bpy

from . import material_display_sync
from .action_anime_shaders import _by_id, _ensure_node_tree
from .action_node_graphs import configure_color_ramp


def build_flat_emissive_material(context, name, color, strength=1.0):
    mat = context.track_id(bpy.data.materials.new(name))
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()
    emit = tree.nodes.new('ShaderNodeEmission')
    emit.inputs['Color'].default_value = tuple(color)
    emit.inputs['Strength'].default_value = float(strength)
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(emit.outputs['Emission'], out.inputs['Surface'])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def build_toon_material(context, name, base_color, shadow_color=None, rim_color=None,
                        rim_strength=0.18, shadow_size=0.62, shadow_smooth=0.06, fill_strength=0.34):
    """EEVEE + Cycles compatible 2-band stylized anime Toon material with warm shadow fill & rim."""
    mat = context.track_id(bpy.data.materials.new(name))
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()
    r, g, b, a = base_color
    sh = list(shadow_color) if shadow_color is not None else [
        r * 0.56, g * 0.52, min(1.0, b * 0.62 + 0.03), float(a),
    ]
    toon = tree.nodes.new('ShaderNodeBsdfToon')
    toon.component = 'DIFFUSE'
    toon.inputs['Color'].default_value = tuple(base_color)
    toon.inputs['Size'].default_value = float(shadow_size)
    toon.inputs['Smooth'].default_value = float(shadow_smooth)

    fill = tree.nodes.new('ShaderNodeEmission')
    fill.inputs['Color'].default_value = tuple(sh)
    fill.inputs['Strength'].default_value = float(fill_strength)

    add_sh = tree.nodes.new('ShaderNodeAddShader')
    tree.links.new(toon.outputs['BSDF'], add_sh.inputs[0])
    tree.links.new(fill.outputs['Emission'], add_sh.inputs[1])
    cur = add_sh.outputs['Shader']

    if float(rim_strength) > 1e-4:
        lw = tree.nodes.new('ShaderNodeLayerWeight')
        lw.inputs['Blend'].default_value = 0.45
        mr = tree.nodes.new('ShaderNodeMapRange')
        mr.clamp = True
        mr.interpolation_type = 'SMOOTHSTEP'
        mr.inputs['From Min'].default_value = 0.62
        mr.inputs['From Max'].default_value = 0.85
        mr.inputs['To Min'].default_value = 0.0
        mr.inputs['To Max'].default_value = float(rim_strength)
        tree.links.new(lw.outputs['Facing'], mr.inputs['Value'])
        rim_e = tree.nodes.new('ShaderNodeEmission')
        rim_e.inputs['Color'].default_value = tuple(rim_color or [1.0, 0.96, 0.92, 1.0])
        tree.links.new(mr.outputs['Result'], rim_e.inputs['Strength'])
        add_r = tree.nodes.new('ShaderNodeAddShader')
        tree.links.new(cur, add_r.inputs[0])
        tree.links.new(rim_e.outputs['Emission'], add_r.inputs[1])
        cur = add_r.outputs['Shader']

    out = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(cur, out.inputs['Surface'])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def build_sclera_material(context, name, sclera_color):
    """Anime sclera with subtle cool lavender upper-eyelid shadow band (EEVEE + Cycles)."""
    mat = context.track_id(bpy.data.materials.new(name))
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()
    tc = tree.nodes.new('ShaderNodeTexCoord')
    sep = tree.nodes.new('ShaderNodeSeparateXYZ')
    ramp = tree.nodes.new('ShaderNodeValToRGB')
    r, g, b, a = sclera_color
    shadow = [r * 0.78, g * 0.80, min(1.0, b * 0.90), float(a)]
    configure_color_ramp(ramp, 'LINEAR', 'RGB', [
        [0.0, list(sclera_color)], [0.68, list(sclera_color)], [0.82, shadow], [1.0, shadow],
    ])
    emit = tree.nodes.new('ShaderNodeEmission')
    emit.inputs['Strength'].default_value = 1.0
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


def build_iris_material(context, name, params):
    """Procedural Blender 5.3 anime iris shader: limbal ring, gradient, bottom crescent, pupil & catchlights."""
    mat = context.track_id(bpy.data.materials.new(name))
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()

    iris = list(params['iris_color'])
    sec = list(params['iris_secondary_color'])
    # Classic Genshin/Star Rail depth: deep dark upper-third shadow -> rich mid iris -> luminous bottom crescent
    deep_top = [iris[0] * 0.14, iris[1] * 0.13, iris[2] * 0.24, 1.0]
    dark_top = [iris[0] * 0.26, iris[1] * 0.26, iris[2] * 0.38, 1.0]
    pupil_col = [iris[0] * 0.09, iris[1] * 0.08, iris[2] * 0.16, 1.0]
    limbal_col = [iris[0] * 0.14, iris[1] * 0.14, iris[2] * 0.24, 1.0]

    tc = tree.nodes.new('ShaderNodeTexCoord')
    sep = tree.nodes.new('ShaderNodeSeparateXYZ')
    tree.links.new(tc.outputs['UV'], sep.inputs['Vector'])
    u_s, v_s = sep.outputs['X'], sep.outputs['Y']

    v_ramp = tree.nodes.new('ShaderNodeValToRGB')
    configure_color_ramp(v_ramp, 'LINEAR', 'RGB', [
        [0.06, iris], [0.22, sec], [0.38, sec], [0.52, iris], [0.66, dark_top], [0.82, deep_top], [1.0, deep_top],
    ])
    tree.links.new(v_s, v_ramp.inputs['Fac'])

    inner_mask = _circle_mask(tree, u_s, v_s, 0.5, 0.5, 0.43, 0.44, edge=0.14)
    limbal_mix = tree.nodes.new('ShaderNodeMix')
    limbal_mix.data_type = 'RGBA'
    limbal_mix.clamp_factor = True
    tree.links.new(inner_mask, _by_id(limbal_mix.inputs, 'Factor_Float'))
    _by_id(limbal_mix.inputs, 'A_Color').default_value = limbal_col
    tree.links.new(v_ramp.outputs['Color'], _by_id(limbal_mix.inputs, 'B_Color'))

    pupil_mask = _circle_mask(tree, u_s, v_s, 0.5, 0.52, 0.14, 0.19, edge=0.18)
    pupil_mix = tree.nodes.new('ShaderNodeMix')
    pupil_mix.data_type = 'RGBA'
    pupil_mix.clamp_factor = True
    tree.links.new(pupil_mask, _by_id(pupil_mix.inputs, 'Factor_Float'))
    tree.links.new(_by_id(limbal_mix.outputs, 'Result_Color'), _by_id(pupil_mix.inputs, 'A_Color'))
    _by_id(pupil_mix.inputs, 'B_Color').default_value = pupil_col

    hl_style = params['highlight_style']
    hl_mask = _circle_mask(tree, u_s, v_s, 0.34, 0.68, 0.11, 0.11, edge=0.18)
    if hl_style == 'DUAL':
        hl_mask = _max_masks(tree, hl_mask, _circle_mask(tree, u_s, v_s, 0.68, 0.34, 0.055, 0.055, edge=0.20), True)
    elif hl_style == 'STAR':
        star = _max_masks(tree, _circle_mask(tree, u_s, v_s, 0.35, 0.66, 0.16, 0.04, 0.20),
                          _circle_mask(tree, u_s, v_s, 0.35, 0.66, 0.04, 0.16, 0.20))
        hl_mask = _max_masks(tree, star, _circle_mask(tree, u_s, v_s, 0.68, 0.35, 0.05, 0.05, 0.20), True)
    elif hl_style == 'HEART':
        lobes = _max_masks(tree, _circle_mask(tree, u_s, v_s, 0.31, 0.69, 0.075, 0.075, 0.20),
                           _circle_mask(tree, u_s, v_s, 0.40, 0.69, 0.075, 0.075, 0.20))
        hl_mask = _max_masks(tree, lobes, _circle_mask(tree, u_s, v_s, 0.355, 0.61, 0.07, 0.08, 0.20), True)

    hl_mix = tree.nodes.new('ShaderNodeMix')
    hl_mix.data_type = 'RGBA'
    hl_mix.clamp_factor = True
    tree.links.new(hl_mask, _by_id(hl_mix.inputs, 'Factor_Float'))
    tree.links.new(_by_id(pupil_mix.outputs, 'Result_Color'), _by_id(hl_mix.inputs, 'A_Color'))
    _by_id(hl_mix.inputs, 'B_Color').default_value = (1.0, 1.0, 1.0, 1.0)

    emit = tree.nodes.new('ShaderNodeEmission')
    emit.inputs['Strength'].default_value = 1.0
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(_by_id(hl_mix.outputs, 'Result_Color'), emit.inputs['Color'])
    tree.links.new(emit.outputs['Emission'], out.inputs['Surface'])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def build_hair_material(context, name, params):
    """Procedural Blender 5.3 anime hair shader: root-to-tip ombre + horizontal angel-ring highlight."""
    mat = context.track_id(bpy.data.materials.new(name))
    tree = _ensure_node_tree(context, mat)
    tree.nodes.clear()

    base = list(params['hair_color'])
    tip = list(params['tip_color']) if params['tip_color'] is not None else [
        min(1.0, base[0] * 1.18 + 0.05), min(1.0, base[1] * 1.16 + 0.05), min(1.0, base[2] * 1.20 + 0.06), 1.0,
    ]
    root = [base[0] * 0.68, base[1] * 0.68, base[2] * 0.74, 1.0]
    shadow = [base[0] * 0.45, base[1] * 0.44, min(1.0, base[2] * 0.58 + 0.04), 1.0]
    ring_col = [min(1.0, base[0] * 1.45 + 0.35), min(1.0, base[1] * 1.45 + 0.35), min(1.0, base[2] * 1.45 + 0.38), 1.0]

    tc = tree.nodes.new('ShaderNodeTexCoord')
    sep = tree.nodes.new('ShaderNodeSeparateXYZ')
    tree.links.new(tc.outputs['UV'], sep.inputs['Vector'])

    ombre = tree.nodes.new('ShaderNodeValToRGB')
    configure_color_ramp(ombre, 'LINEAR', 'RGB', [[0.0, root], [0.22, base], [0.72, base], [1.0, tip]])
    tree.links.new(sep.outputs['Y'], ombre.inputs['Fac'])

    u_wave = tree.nodes.new('ShaderNodeMath')
    u_wave.operation = 'MULTIPLY'
    u_wave.inputs[1].default_value = 18.85
    tree.links.new(sep.outputs['X'], u_wave.inputs[0])
    u_sin = tree.nodes.new('ShaderNodeMath')
    u_sin.operation = 'SINE'
    tree.links.new(u_wave.outputs['Value'], u_sin.inputs[0])
    u_off = tree.nodes.new('ShaderNodeMath')
    u_off.operation = 'MULTIPLY'
    u_off.inputs[1].default_value = 0.025
    tree.links.new(u_sin.outputs['Value'], u_off.inputs[0])
    v_mod = tree.nodes.new('ShaderNodeMath')
    v_mod.operation = 'ADD'
    tree.links.new(sep.outputs['Y'], v_mod.inputs[0])
    tree.links.new(u_off.outputs['Value'], v_mod.inputs[1])

    ring_ramp = tree.nodes.new('ShaderNodeValToRGB')
    configure_color_ramp(ring_ramp, 'LINEAR', 'RGB', [
        [0.0, [0, 0, 0, 1]], [0.19, [0, 0, 0, 1]], [0.23, [1, 1, 1, 1]],
        [0.31, [1, 1, 1, 1]], [0.35, [0, 0, 0, 1]], [1.0, [0, 0, 0, 1]],
    ])
    tree.links.new(v_mod.outputs['Value'], ring_ramp.inputs['Fac'])
    ring_str = tree.nodes.new('ShaderNodeMath')
    ring_str.operation = 'MULTIPLY'
    ring_str.use_clamp = True
    ring_str.inputs[1].default_value = float(params['angel_ring_strength']) * 0.72
    tree.links.new(ring_ramp.outputs['Color'], ring_str.inputs[0])

    ring_mix = tree.nodes.new('ShaderNodeMix')
    ring_mix.data_type = 'RGBA'
    ring_mix.clamp_factor = True
    tree.links.new(ring_str.outputs['Value'], _by_id(ring_mix.inputs, 'Factor_Float'))
    tree.links.new(ombre.outputs['Color'], _by_id(ring_mix.inputs, 'A_Color'))
    _by_id(ring_mix.inputs, 'B_Color').default_value = ring_col

    toon = tree.nodes.new('ShaderNodeBsdfToon')
    toon.component = 'DIFFUSE'
    toon.inputs['Size'].default_value = 0.62
    toon.inputs['Smooth'].default_value = 0.06
    tree.links.new(_by_id(ring_mix.outputs, 'Result_Color'), toon.inputs['Color'])

    fill = tree.nodes.new('ShaderNodeEmission')
    fill.inputs['Color'].default_value = shadow
    fill.inputs['Strength'].default_value = 0.34
    add_sh = tree.nodes.new('ShaderNodeAddShader')
    tree.links.new(toon.outputs['BSDF'], add_sh.inputs[0])
    tree.links.new(fill.outputs['Emission'], add_sh.inputs[1])

    out = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(add_sh.outputs['Shader'], out.inputs['Surface'])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def build_hair_tie_material(context, name, params):
    base = list(params['hair_color'])
    accent = [min(1.0, 0.92 - 0.3 * base[0]), min(1.0, 0.25 + 0.3 * base[1]), min(1.0, 0.32 + 0.2 * base[2]), 1.0]
    return build_toon_material(context, name, accent, rim_strength=0.15)
