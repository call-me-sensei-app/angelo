# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 staged kernel for ``material_pbr_preset``.

Builds 20 verified procedural PBR Principled BSDF shader graphs on disposable staged
materials with EEVEE Next raytraced refraction on transmissive presets, procedural
weathering (``wear``), face/slot/also assignment, shared-edit policy, and Solid-view
display synchronization (``material_display_sync``).
"""

import bpy

from .action_context import _face_selection, _mesh, _readback
from .action_pbr_spec import default_preset_name, resolved_preset_values
from .program_material_slots import appended_slot
from .refusal_codes import RefusalError


def _by_id(sockets, identifier):
    sock = next((s for s in sockets if s.identifier == identifier), None) or sockets.get(identifier)
    if sock is None:
        raise RefusalError(f'material_pbr_preset missing Blender 5.3 socket {identifier!r}', code='INTERNAL_ERROR')
    return sock


def _add_node(tree, bl_idname, name, loc):
    node = tree.nodes.new(bl_idname)
    node.name = node.label = name
    node.location = loc
    return node


def _mix_rgba(tree, name, loc, blend_type='MIX', clamp_factor=True, clamp_result=True):
    mix = _add_node(tree, 'ShaderNodeMix', name, loc)
    mix.data_type, mix.blend_type = 'RGBA', blend_type
    mix.clamp_factor, mix.clamp_result = clamp_factor, clamp_result
    return mix


def _map_range(tree, name, loc, f0, f1, t0, t1, clamp=True):
    mr = _add_node(tree, 'ShaderNodeMapRange', name, loc)
    mr.clamp = clamp
    for key, val in (('From Min', f0), ('From Max', f1), ('To Min', t0), ('To Max', t1)):
        mr.inputs[key].default_value = float(val)
    return mr


def _math(tree, name, loc, op, clamp=False):
    node = _add_node(tree, 'ShaderNodeMath', name, loc)
    node.operation, node.use_clamp = op, clamp
    return node


def _noise(tree, name, loc, vec_out, scale, detail=6.0, roughness=0.55, distortion=0.0):
    n = _add_node(tree, 'ShaderNodeTexNoise', name, loc)
    n.inputs['Scale'].default_value = float(scale)
    n.inputs['Detail'].default_value = float(detail)
    n.inputs['Roughness'].default_value = float(roughness)
    n.inputs['Distortion'].default_value = float(distortion)
    tree.links.new(vec_out, n.inputs['Vector'])
    return n


def _coord_and_mapping(tree, scale_xyz):
    tc = _add_node(tree, 'ShaderNodeTexCoord', 'PBR_TexCoord', (-1250, 0))
    mp = _add_node(tree, 'ShaderNodeMapping', 'PBR_Mapping', (-1040, 0))
    mp.inputs['Scale'].default_value = scale_xyz
    tree.links.new(tc.outputs['Object'], mp.inputs['Vector'])
    return tc, mp.outputs['Vector']


def _triplanar_masonry_vec(tree, tc, scale_xyz):
    """Map 3D Object coords to 2D masonry (horiz, vert, 0) for XY floors, XZ walls and YZ walls."""
    sp = _add_node(tree, 'ShaderNodeSeparateXYZ', 'BrickPosXYZ', (-1180, 260))
    sn = _add_node(tree, 'ShaderNodeSeparateXYZ', 'BrickNormXYZ', (-1180, 440))
    tree.links.new(tc.outputs['Object'], sp.inputs['Vector'])
    tree.links.new(tc.outputs['Normal'], sn.inputs['Vector'])
    ax = _math(tree, 'BrickAbsNX', (-1020, 500), 'ABSOLUTE')
    ay = _math(tree, 'BrickAbsNY', (-1020, 420), 'ABSOLUTE')
    az = _math(tree, 'BrickAbsNZ', (-1020, 340), 'ABSOLUTE')
    for src, dst in ((sn.outputs['X'], ax), (sn.outputs['Y'], ay), (sn.outputs['Z'], az)):
        tree.links.new(src, dst.inputs[0])
    is_x_wall = _math(tree, 'BrickIsXWall', (-860, 480), 'GREATER_THAN')
    tree.links.new(ax.outputs['Value'], is_x_wall.inputs[0])
    tree.links.new(ay.outputs['Value'], is_x_wall.inputs[1])
    max_xy = _math(tree, 'BrickMaxNXY', (-860, 380), 'MAXIMUM')
    tree.links.new(ax.outputs['Value'], max_xy.inputs[0])
    tree.links.new(ay.outputs['Value'], max_xy.inputs[1])
    is_floor = _math(tree, 'BrickIsFloor', (-700, 380), 'GREATER_THAN')
    tree.links.new(az.outputs['Value'], is_floor.inputs[0])
    tree.links.new(max_xy.outputs['Value'], is_floor.inputs[1])
    mh = _add_node(tree, 'ShaderNodeMix', 'BrickHoriz', (-700, 260))
    mh.data_type = 'FLOAT'
    tree.links.new(is_x_wall.outputs['Value'], _by_id(mh.inputs, 'Factor_Float'))
    tree.links.new(sp.outputs['X'], _by_id(mh.inputs, 'A_Float'))
    tree.links.new(sp.outputs['Y'], _by_id(mh.inputs, 'B_Float'))
    mv = _add_node(tree, 'ShaderNodeMix', 'BrickVert', (-700, 120))
    mv.data_type = 'FLOAT'
    tree.links.new(is_floor.outputs['Value'], _by_id(mv.inputs, 'Factor_Float'))
    tree.links.new(sp.outputs['Z'], _by_id(mv.inputs, 'A_Float'))
    tree.links.new(sp.outputs['Y'], _by_id(mv.inputs, 'B_Float'))
    comb = _add_node(tree, 'ShaderNodeCombineXYZ', 'BrickPlanarUV', (-540, 200))
    tree.links.new(_by_id(mh.outputs, 'Result_Float'), comb.inputs['X'])
    tree.links.new(_by_id(mv.outputs, 'Result_Float'), comb.inputs['Y'])
    mp = _add_node(tree, 'ShaderNodeMapping', 'BrickPlanarMap', (-400, 200))
    mp.inputs['Scale'].default_value = scale_xyz
    tree.links.new(comb.outputs['Vector'], mp.inputs['Vector'])
    return mp.outputs['Vector']


def _weighted_sum(tree, name, loc, out_a, w_a, out_b, w_b, clamp=True):
    sc = _math(tree, name + 'Scale', (loc[0] - 80, loc[1] - 100), 'MULTIPLY')
    tree.links.new(out_b, sc.inputs[0])
    sc.inputs[1].default_value = float(w_b)
    add = _math(tree, name, loc, 'MULTIPLY_ADD', clamp=clamp)
    tree.links.new(out_a, add.inputs[0])
    add.inputs[1].default_value = float(w_a)
    tree.links.new(sc.outputs['Value'], add.inputs[2])
    return add.outputs['Value']


def _color_and_rough(tree, tag, fac_col, fac_r, col_a, col_b, r_from, r_to):
    mix = _mix_rgba(tree, tag + 'Color', (-360, 180))
    tree.links.new(fac_col, _by_id(mix.inputs, 'Factor_Float'))
    _by_id(mix.inputs, 'A_Color').default_value = col_a
    _by_id(mix.inputs, 'B_Color').default_value = col_b
    rmap = _map_range(tree, tag + 'Rough', (-360, -20), r_from[0], r_from[1], r_to[0], r_to[1])
    tree.links.new(fac_r, rmap.inputs['Value'])
    return _by_id(mix.outputs, 'Result_Color'), rmap.outputs['Result']


def _build_pattern(tree, cfg):
    """Build procedural color/roughness/height sockets for the preset's surface pattern."""
    pat, col, sec, r, s = cfg['pattern'], cfg['color'], cfg['secondary'], cfg['roughness'], cfg['scale']

    if pat in ('CLEAN', 'NEON'):
        return None, None, None, 0.003

    if pat == 'BRUSHED':
        _, vec = _coord_and_mapping(tree, (s, 18.0 * s, s))
        n = _noise(tree, 'BrushedNoise', (-760, 80), vec, 12.0, detail=8.0, roughness=0.62)
        fac = _by_id(n.outputs, 'Fac')
        c_out, r_out = _color_and_rough(tree, 'Brushed', fac, fac, col, sec,
                                        (0.2, 0.8), (max(0.02, r * 0.72), min(1.0, r * 1.28)))
        return c_out, r_out, fac, 0.003

    if pat in ('MICRO_NOISE', 'STIPPLE', 'FROST'):
        _, vec = _coord_and_mapping(tree, (s, s, s))
        n_scale = 24.0 if pat == 'MICRO_NOISE' else (65.0 if pat == 'STIPPLE' else 85.0)
        n = _noise(tree, 'SurfaceNoise', (-760, 80), vec, n_scale, detail=5.0 if pat == 'MICRO_NOISE' else 7.0,
                   roughness=0.58)
        fac = _by_id(n.outputs, 'Fac')
        fmap = _map_range(tree, 'ColorMixFac', (-580, 180), 0.25, 0.75, 0.0, 0.35 if pat == 'MICRO_NOISE' else 0.55)
        tree.links.new(fac, fmap.inputs['Value'])
        spread = 0.06 if pat == 'MICRO_NOISE' else 0.14
        c_out, r_out = _color_and_rough(tree, 'Surface', fmap.outputs['Result'], fac, col, sec,
                                        (0.2, 0.8), (max(0.01, r - spread), min(1.0, r + spread)))
        return c_out, r_out, fac, (0.002 if pat == 'MICRO_NOISE' else 0.005)

    if pat == 'PITTED_METAL':
        _, vec = _coord_and_mapping(tree, (s, s, s))
        n = _noise(tree, 'IronNoise', (-780, 140), vec, 28.0, detail=10.0, roughness=0.72)
        vor = _add_node(tree, 'ShaderNodeTexVoronoi', 'IronPits', (-780, -120))
        vor.feature, vor.inputs['Scale'].default_value = 'F1', 40.0
        tree.links.new(vec, vor.inputs['Vector'])
        comb = _math(tree, 'PitCombine', (-560, -80), 'MULTIPLY', clamp=True)
        tree.links.new(_by_id(n.outputs, 'Fac'), comb.inputs[0])
        tree.links.new(vor.outputs['Distance'], comb.inputs[1])
        fac = _by_id(n.outputs, 'Fac')
        c_out, r_out = _color_and_rough(tree, 'Iron', fac, fac, col, sec,
                                        (0.15, 0.85), (max(0.05, r - 0.16), min(1.0, r + 0.18)))
        return c_out, r_out, comb.outputs['Value'], 0.008

    if pat == 'RIPPLE':
        _, vec = _coord_and_mapping(tree, (s, s, s))
        n1 = _noise(tree, 'WaterSwell', (-780, 100), vec, 5.5, detail=4.0, roughness=0.45)
        n2 = _noise(tree, 'WaterRipple', (-780, -140), vec, 18.0, detail=6.0, roughness=0.55)
        h_out = _weighted_sum(tree, 'RippleMix', (-520, -40), _by_id(n1.outputs, 'Fac'), 0.7,
                              _by_id(n2.outputs, 'Fac'), 0.3, clamp=False)
        fmap = _map_range(tree, 'WaterTintFac', (-520, 180), 0.25, 0.75, 0.0, 0.25)
        tree.links.new(_by_id(n1.outputs, 'Fac'), fmap.inputs['Value'])
        mix = _mix_rgba(tree, 'WaterTint', (-320, 180))
        tree.links.new(fmap.outputs['Result'], _by_id(mix.inputs, 'Factor_Float'))
        _by_id(mix.inputs, 'A_Color').default_value = col
        _by_id(mix.inputs, 'B_Color').default_value = sec
        return _by_id(mix.outputs, 'Result_Color'), None, h_out, 0.015

    if pat == 'WOOD_GRAIN':
        _, vec = _coord_and_mapping(tree, (s, s, 0.25 * s))
        wave = _add_node(tree, 'ShaderNodeTexWave', 'WoodRings', (-780, 160))
        wave.wave_type, wave.rings_direction = 'RINGS', 'Z'
        for k, v in (('Scale', 3.5), ('Distortion', 6.5), ('Detail', 6.0), ('Detail Scale', 2.0)):
            wave.inputs[k].default_value = v
        tree.links.new(vec, wave.inputs['Vector'])
        fine = _noise(tree, 'WoodFibers', (-780, -140), vec, 28.0, detail=8.0, roughness=0.65)
        comb = _weighted_sum(tree, 'WoodCombine', (-540, 40), _by_id(wave.outputs, 'Fac'), 0.75,
                             _by_id(fine.outputs, 'Fac'), 0.25)
        c_out, r_out = _color_and_rough(tree, 'Wood', comb, comb, col, sec,
                                        (0.1, 0.9), (max(0.08, r - 0.14), min(1.0, r + 0.16)))
        return c_out, r_out, comb, 0.008

    if pat == 'STONE_CRACK':
        _, vec = _coord_and_mapping(tree, (s, s, s))
        n = _noise(tree, 'StoneNoise', (-780, 140), vec, 8.0, detail=10.0, roughness=0.68)
        vor = _add_node(tree, 'ShaderNodeTexVoronoi', 'StoneCracks', (-780, -140))
        vor.feature, vor.inputs['Scale'].default_value = 'DISTANCE_TO_EDGE', 4.0
        tree.links.new(vec, vor.inputs['Vector'])
        crack = _map_range(tree, 'CrackMask', (-580, -140), 0.0, 0.12, 0.0, 1.0)
        tree.links.new(vor.outputs['Distance'], crack.inputs['Value'])
        height = _math(tree, 'StoneHeight', (-420, -120), 'MULTIPLY', clamp=True)
        tree.links.new(_by_id(n.outputs, 'Fac'), height.inputs[0])
        tree.links.new(crack.outputs['Result'], height.inputs[1])
        c_out, r_out = _color_and_rough(tree, 'Stone', height.outputs['Value'], _by_id(n.outputs, 'Fac'), sec, col,
                                        (0.0, 1.0), (max(0.15, r - 0.15), min(1.0, r + 0.18)))
        return c_out, r_out, height.outputs['Value'], 0.02

    if pat == 'CONCRETE_MOTTLE':
        _, vec = _coord_and_mapping(tree, (s, s, s))
        macro = _noise(tree, 'ConcreteMacro', (-780, 140), vec, 3.0, detail=6.0, roughness=0.6)
        micro = _noise(tree, 'ConcretePores', (-780, -120), vec, 32.0, detail=10.0, roughness=0.75)
        blend = _weighted_sum(tree, 'ConcreteBlend', (-540, 0), _by_id(macro.outputs, 'Fac'), 0.65,
                              _by_id(micro.outputs, 'Fac'), 0.35)
        c_out, r_out = _color_and_rough(tree, 'Concrete', blend, blend, col, sec,
                                        (0.2, 0.8), (max(0.2, r - 0.12), min(1.0, r + 0.12)))
        return c_out, r_out, blend, 0.014

    if pat == 'BRICK_MORTAR':
        tc, vec = _coord_and_mapping(tree, (s, s, s))
        brick_vec = _triplanar_masonry_vec(tree, tc, (s, s, s))
        brick = _add_node(tree, 'ShaderNodeTexBrick', 'BrickTex', (-760, 120))
        brick.inputs['Scale'].default_value = 4.0
        brick.inputs['Mortar Size'].default_value = 0.025
        brick.inputs['Mortar Smooth'].default_value = 0.1
        brick.inputs['Color1'].default_value = col
        brick.inputs['Color2'].default_value = (col[0] * 0.78, col[1] * 0.74, col[2] * 0.72, col[3])
        brick.inputs['Mortar'].default_value = sec
        tree.links.new(brick_vec, brick.inputs['Vector'])
        grit = _noise(tree, 'BrickGrit', (-760, -160), vec, 26.0, detail=8.0, roughness=0.7)
        mix = _mix_rgba(tree, 'BrickMod', (-420, 160), blend_type='MULTIPLY')
        _by_id(mix.inputs, 'Factor_Float').default_value = 0.22
        tree.links.new(brick.outputs['Color'], _by_id(mix.inputs, 'A_Color'))
        tree.links.new(grit.outputs['Color'], _by_id(mix.inputs, 'B_Color'))
        # Brick Fac is 1 on mortar and 0 on brick: invert so bricks stand proud and mortar is recessed.
        raised = _math(tree, 'BrickRaised', (-580, -120), 'SUBTRACT', clamp=True)
        raised.inputs[0].default_value = 1.0
        tree.links.new(_by_id(brick.outputs, 'Fac'), raised.inputs[1])
        height = _weighted_sum(tree, 'BrickHeight', (-420, -120), raised.outputs['Value'], 0.8,
                               _by_id(grit.outputs, 'Fac'), 0.2)
        rmap = _map_range(tree, 'BrickRough', (-420, -20), 0.0, 1.0, max(0.2, r - 0.08), min(1.0, r + 0.14))
        tree.links.new(_by_id(brick.outputs, 'Fac'), rmap.inputs['Value'])
        return _by_id(mix.outputs, 'Result_Color'), rmap.outputs['Result'], height, 0.02

    if pat == 'WEAVE':
        _, vec = _coord_and_mapping(tree, (s, s, s))
        w1 = _add_node(tree, 'ShaderNodeTexWave', 'WeaveWarp', (-780, 140))
        w2 = _add_node(tree, 'ShaderNodeTexWave', 'WeaveWeft', (-780, -120))
        for w, direction in ((w1, 'X'), (w2, 'Y')):
            w.wave_type, w.bands_direction = 'BANDS', direction
            w.inputs['Scale'].default_value, w.inputs['Distortion'].default_value = 32.0, 1.2
            tree.links.new(vec, w.inputs['Vector'])
        weave = _math(tree, 'WeaveCombine', (-540, 0), 'MAXIMUM', clamp=True)
        tree.links.new(_by_id(w1.outputs, 'Fac'), weave.inputs[0])
        tree.links.new(_by_id(w2.outputs, 'Fac'), weave.inputs[1])
        w_out = weave.outputs['Value']
        c_out, r_out = _color_and_rough(tree, 'Fabric', w_out, w_out, col, sec,
                                        (0.0, 1.0), (max(0.3, r - 0.08), min(1.0, r + 0.08)))
        return c_out, r_out, w_out, 0.005

    if pat == 'PEBBLE':
        _, vec = _coord_and_mapping(tree, (s, s, s))
        vor = _add_node(tree, 'ShaderNodeTexVoronoi', 'LeatherPebble', (-780, 140))
        vor.feature = 'F1'
        vor.inputs['Scale'].default_value, vor.inputs['Randomness'].default_value = 28.0, 0.85
        tree.links.new(vec, vor.inputs['Vector'])
        dome = _math(tree, 'PebbleDome', (-660, 100), 'SUBTRACT', clamp=True)
        dome.inputs[0].default_value = 1.0
        tree.links.new(vor.outputs['Distance'], dome.inputs[1])
        crease = _noise(tree, 'LeatherCrease', (-780, -140), vec, 6.0, detail=6.0, roughness=0.6)
        height = _weighted_sum(tree, 'LeatherHeight', (-540, -60), dome.outputs['Value'], 0.72,
                               _by_id(crease.outputs, 'Fac'), 0.28)
        c_out, r_out = _color_and_rough(tree, 'Leather', height, height, col, sec,
                                        (0.1, 0.9), (max(0.1, r - 0.14), min(1.0, r + 0.16)))
        return c_out, r_out, height, 0.007

    # FLAKE_COAT (CAR_PAINT): metallic flake Voronoi + LayerWeight grazing color shift
    _, vec = _coord_and_mapping(tree, (s, s, s))
    vor = _add_node(tree, 'ShaderNodeTexVoronoi', 'PaintFlakes', (-780, -80))
    vor.feature, vor.inputs['Scale'].default_value = 'F1', 120.0
    tree.links.new(vec, vor.inputs['Vector'])
    lw = _add_node(tree, 'ShaderNodeLayerWeight', 'PaintFresnel', (-780, 180))
    lw.inputs['Blend'].default_value = 0.35
    c_out, r_out = _color_and_rough(tree, 'Paint', lw.outputs['Facing'], vor.outputs['Distance'], col, sec,
                                    (0.0, 1.0), (max(0.04, r - 0.06), min(1.0, r + 0.08)))
    return c_out, r_out, vor.outputs['Distance'], 0.002


def _apply_wear(tree, cfg, color_sock, rough_sock, height_sock):
    """Overlay procedural edge/AO/noise weathering when ``wear > 0``."""
    wear = cfg['wear']
    if wear <= 1e-6:
        return color_sock, rough_sock, height_sock
    tc = _add_node(tree, 'ShaderNodeTexCoord', 'WearCoord', (-920, -420))
    wn = _noise(tree, 'WearNoise', (-700, -420), tc.outputs['Object'], 9.0 * cfg['scale'], detail=8.0, roughness=0.68)
    ao = _add_node(tree, 'ShaderNodeAmbientOcclusion', 'WearAO', (-700, -640))
    ao.samples = 8
    ao.inputs['Distance'].default_value = max(0.02, 0.25 / max(0.1, cfg['scale']))
    inv_ao = _math(tree, 'WearCrevice', (-500, -640), 'SUBTRACT', clamp=True)
    inv_ao.inputs[0].default_value = 1.0
    tree.links.new(ao.outputs['AO'], inv_ao.inputs[1])
    geom = _add_node(tree, 'ShaderNodeNewGeometry', 'WearGeom', (-700, -820))
    edge = _map_range(tree, 'WearEdge', (-500, -820), 0.50, 0.62, 0.0, 1.0)
    tree.links.new(geom.outputs['Pointiness'], edge.inputs['Value'])
    mask_raw = _math(tree, 'WearGeomMask', (-320, -700), 'MAXIMUM', clamp=True)
    tree.links.new(inv_ao.outputs['Value'], mask_raw.inputs[0])
    tree.links.new(edge.outputs['Result'], mask_raw.inputs[1])
    mask_mod = _math(tree, 'WearMod', (-160, -560), 'MULTIPLY', clamp=True)
    tree.links.new(mask_raw.outputs['Value'], mask_mod.inputs[0])
    tree.links.new(_by_id(wn.outputs, 'Fac'), mask_mod.inputs[1])
    mask = _math(tree, 'WearStrength', (0, -560), 'MULTIPLY', clamp=True)
    tree.links.new(mask_mod.outputs['Value'], mask.inputs[0])
    mask.inputs[1].default_value = wear

    if cfg['preset'] == 'COPPER':
        worn_col = (0.28, 0.56, 0.48, 1.0)
    elif cfg['metallic'] > 0.5:
        worn_col = tuple(min(1.0, cfg['color'][i] * 0.6 + 0.25) for i in range(3)) + (1.0,)
    else:
        worn_col = tuple(cfg['secondary'][i] * 0.75 + 0.12 for i in range(3)) + (1.0,)
    wmix = _mix_rgba(tree, 'WearColorMix', (140, 180))
    tree.links.new(mask.outputs['Value'], _by_id(wmix.inputs, 'Factor_Float'))
    if color_sock is not None:
        tree.links.new(color_sock, _by_id(wmix.inputs, 'A_Color'))
    else:
        _by_id(wmix.inputs, 'A_Color').default_value = cfg['color']
    _by_id(wmix.inputs, 'B_Color').default_value = worn_col

    r_add = _math(tree, 'WearRoughAdd', (140, -40), 'MULTIPLY_ADD', clamp=True)
    tree.links.new(mask.outputs['Value'], r_add.inputs[0])
    r_add.inputs[1].default_value = 0.38
    if rough_sock is not None:
        tree.links.new(rough_sock, r_add.inputs[2])
    else:
        r_add.inputs[2].default_value = cfg['roughness']

    if height_sock is not None:
        h_add = _math(tree, 'WearHeightAdd', (140, -240), 'MULTIPLY_ADD', clamp=True)
        tree.links.new(mask.outputs['Value'], h_add.inputs[0])
        h_add.inputs[1].default_value = 0.25
        tree.links.new(height_sock, h_add.inputs[2])
        height_out = h_add.outputs['Value']
    else:
        height_out = mask.outputs['Value']

    return _by_id(wmix.outputs, 'Result_Color'), r_add.outputs['Value'], height_out


def build_pbr_preset_graph(context, material, params):
    """Build a verified Blender 5.3 procedural PBR Principled BSDF graph on ``material``."""
    if material.node_tree is None:
        raise RefusalError('Material has no shader node tree', code='INTERNAL_ERROR')
    from .matsynth_pbr import build_matsynth_preset_graph
    native_res = build_matsynth_preset_graph(context, material, params)
    if native_res is not None:
        return native_res
    if context is not None:  # An Undoable garment operator owns its new material directly.
        context.owned_ids.add(material.node_tree)
    tree = material.node_tree
    tree.nodes.clear()
    cfg = resolved_preset_values(params)

    bsdf = _add_node(tree, 'ShaderNodeBsdfPrincipled', 'Principled BSDF', (520, 80))
    out = _add_node(tree, 'ShaderNodeOutputMaterial', 'Material Output', (840, 80))
    tree.links.new(bsdf.outputs['BSDF'], out.inputs['Surface'])

    for sock_name, value in (
        ('Base Color', cfg['color']), ('Metallic', cfg['metallic']), ('Roughness', cfg['roughness']),
        ('IOR', cfg['ior']), ('Specular IOR Level', cfg['specular']), ('Transmission Weight', cfg['transmission']),
        ('Coat Weight', cfg['coat_weight']), ('Coat Roughness', cfg['coat_roughness']),
        ('Sheen Weight', cfg['sheen_weight']), ('Anisotropic', cfg['anisotropic']),
    ):
        bsdf.inputs[sock_name].default_value = value
    if cfg['emission_strength'] > 0.0:
        bsdf.inputs['Emission Color'].default_value = cfg['color']
        bsdf.inputs['Emission Strength'].default_value = cfg['emission_strength']

    color_sock, rough_sock, height_sock, bump_dist = _build_pattern(tree, cfg)
    color_sock, rough_sock, height_sock = _apply_wear(tree, cfg, color_sock, rough_sock, height_sock)
    if color_sock is not None:
        tree.links.new(color_sock, bsdf.inputs['Base Color'])
    if rough_sock is not None:
        tree.links.new(rough_sock, bsdf.inputs['Roughness'])
    explicit_bump = params.get('bump_strength') is not None
    bump_str = cfg['bump_strength'] + (
        0.12 * cfg['wear'] if (not explicit_bump and cfg['bump_strength'] <= 1e-6 and cfg['wear'] > 1e-6) else 0.0
    )
    if height_sock is not None and bump_str > 1e-6:
        bump = _add_node(tree, 'ShaderNodeBump', 'PBR_Bump', (300, -180))
        bump.inputs['Strength'].default_value = min(1.0, bump_str)
        bump.inputs['Distance'].default_value = bump_dist
        tree.links.new(height_sock, bump.inputs['Height'])
        tree.links.new(bump.outputs['Normal'], bsdf.inputs['Normal'])

    if hasattr(material, 'use_raytrace_refraction'):
        material.use_raytrace_refraction = bool(cfg['transmissive'])
    if cfg['transmissive'] and hasattr(material, 'surface_render_method'):
        material.surface_render_method = 'DITHERED'

    from . import node_graph_auto_layout
    node_graph_auto_layout.finalize_generated_tree(tree)
    return len(tree.nodes), len(tree.links), cfg


def apply_material_pbr_preset(context, obj, operation):
    """Staged kernel for ``material_pbr_preset`` honoring slot/faces/also/shared/display sync."""
    from . import action_materials as materials, material_display_sync as display, material_sharing
    from .action_nodes import _edit_in_place, _existing, _named_faces
    from .node_edit import library_copy, logical_name
    from .node_edit_commit import edits_in_place
    from .node_edit_spec import MODE

    mesh = _mesh(context, obj, slots=True)
    params = operation['parameters']
    existing = _existing(context, obj, operation)
    stated = materials.defined(context, operation) if existing is None and edits_in_place(operation) else None

    if existing is not None:
        material = _edit_in_place(context, obj, operation, existing[1])
        slot = next(i for i, item in enumerate(obj.material_slots) if item.material == material)
        slot = slot if params['slot'] == -1 else params['slot']
        selected = _named_faces(mesh, params)
    else:
        selected = _face_selection(mesh, params)
        slot = appended_slot(context, operation['target'], len(mesh.materials)) if params['slot'] == -1 else params['slot']
        if slot > len(mesh.materials) or slot >= 32:
            raise RefusalError('Material slot must be existing or the next append slot, with at most 32 slots',
                               code='VALIDATION')

    if stated is not None:
        material = stated
        nodes_count = len(material.node_tree.nodes) if material.node_tree else 0
        links_count = len(material.node_tree.links) if material.node_tree else 0
    else:
        if existing is None:
            mat_name = params['name'] if params['name'] is not None else default_preset_name(params['preset'])
            material = context.track_id(bpy.data.materials.new(mat_name))
            if edits_in_place(operation) and material.name != params['name']:
                raise RefusalError(str(materials.name_taken(operation['kind'], params['name'])), code='VALIDATION')
            if material.node_tree is None:
                material.use_nodes = True
            context.owned_ids.add(material.node_tree)
        shown = display.derived(material) if existing is not None else None
        nodes_count, links_count, _cfg = build_pbr_preset_graph(context, material, params)
        display.sync(material, display.CREATED if existing is None else display.EDITED, before=shown)
        if edits_in_place(operation):
            materials.remember(context, operation, material, held=existing is not None)

    if existing is None:
        materials.place(obj, mesh, material, slot, [])
    for polygon in selected:
        polygon.material_index = slot
    if obj.material_slots[slot].material != material:
        raise RefusalError('Native material assignment did not update the effective object slot', code='INTERNAL_ERROR')

    isolated = material.get(MODE) == 'ASSIGN'
    name = (materials.result_name(context, material) if stated is not None or isolated
            else logical_name(context, operation['target'], material))
    result = _readback(
        obj, operation, material=name, preset=params['preset'], slot=slot,
        slot_link=obj.material_slots[slot].link, assigned_faces=len(selected),
        nodes=nodes_count, links=links_count, **materials.also(context, operation, material, existing is not None),
    )
    if existing is not None:
        result['edited_in_place'] = True
        copied = library_copy(material)
        if copied is not None:
            result['library_copy'] = copied
        users = material_sharing.users_of(material)
        if users is not None:
            result.update(shared_policy='ALL_USERS', shared_users=users[:material_sharing.MAX_NAMED_USERS],
                          shared_user_count=len(users))
    elif stated is not None:
        result['reused'] = True
    return result
