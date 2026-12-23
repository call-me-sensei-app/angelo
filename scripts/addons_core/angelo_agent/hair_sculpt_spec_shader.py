# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Genshin/HSR-grade procedural anime cel hair shader (character-agnostic, pure Blender nodes).

Architecture (learned from HoYoverse cel-hair rendering, 100% procedural & character-agnostic):
1. View-consistent cel lighting mix (``cel_emission_mix`` + clamped ``Principled BSDF``) so all 360-deg
   angles maintain cohesive hair value without directional key-light front washout.
2. View-aligned top-biased half-vector (``H = normalize(Incoming + (0, 0, k))``) cel shading:
   - Automatically places the arched angel-ring halo along the curved upper dome shoulders (leaving the
     crown parting zenith velvety dark!) on EVERY camera angle (000/090/180/270/turntable).
   - Naturally illuminates upward-tilted lower curl bellies while deepening curl undersides into rich shadow.
3. Painterly chunky UV.X comb-tooth breakup (low-frequency strand bands + subtle micro-fibers with per-lock
   ``ObjectInfo.Random`` phase) for crisp Genshin/HSR cel highlight petals instead of noisy pinstripes.
4. Real 3D raytraced inter-lock contact shadows (``ShaderNodeAmbientOcclusion``) + parting-root deepening +
   subtle warm Fresnel silhouette rim catchlight.
"""


def validate_edge_ink(cfg):
    """Reject malformed edge settings before the builder creates any scene data."""
    from .refusal_codes import RefusalError

    keys = {'edge_ink_strength', 'edge_ink_width', 'edge_ink_rgb'}
    if not isinstance(cfg, dict) or not keys.intersection(cfg):
        return
    if str(cfg.get('highlight_mode', '')).lower() not in ('strand_uv', 'anime_comb', 'dome_comb'):
        raise RefusalError('edge_ink requires strand_uv, anime_comb or dome_comb highlight_mode', code='VALIDATION')
    for key, lo, hi in (('edge_ink_strength', 0, 1), ('edge_ink_width', 0.005, 0.25)):
        value = cfg.get(key)
        if key in cfg and (type(value) not in (int, float) or not lo <= value <= hi):
            raise RefusalError(f'material.{key} must be between {lo} and {hi}', code='VALIDATION')
    if 'edge_ink_rgb' in cfg:
        rgb = cfg['edge_ink_rgb']
        if (not isinstance(rgb, (tuple, list)) or len(rgb) != 3
                or any(type(c) not in (int, float) or not 0 <= c <= 1 for c in rgb)):
            raise RefusalError('material.edge_ink_rgb requires three numbers in [0,1]', code='VALIDATION')


def _rgb3(val, default):
    if isinstance(val, (list, tuple)) and len(val) >= 3:
        return (max(0.0, float(val[0])), max(0.0, float(val[1])), max(0.0, float(val[2])))
    return tuple(float(c) for c in default)


def _lerp_rgb(a, b, t):
    w = max(0.0, min(1.0, float(t)))
    return (a[0] + (b[0] - a[0]) * w, a[1] + (b[1] - a[1]) * w, a[2] + (b[2] - a[2]) * w)


def parse_anime_hair_shader_cfg(style_cfg=None):
    """Pure-Python normalizer for ``spec['material']`` anime cel hair parameters."""
    cfg = style_cfg if isinstance(style_cfg, dict) else {}
    mode = str(cfg.get('highlight_mode', 'strand_uv')).strip().lower()
    is_comb = mode in ('anime_comb', 'dome_comb') or bool(cfg.get('comb_halo', False))
    base_rgb = _rgb3(cfg.get('base_rgb'), (0.056, 0.033, 0.029) if is_comb else (0.092, 0.049, 0.042))
    shadow_rgb = _rgb3(cfg.get('shadow_rgb'), (0.026, 0.015, 0.013) if is_comb else (0.046, 0.024, 0.022))
    hi_rgb = _rgb3(cfg.get('highlight_rgb'), (0.37, 0.21, 0.185) if is_comb else (0.245, 0.145, 0.125))
    sec_hi_rgb = _rgb3(cfg.get('secondary_highlight_rgb'), _lerp_rgb(base_rgb, hi_rgb, 0.34))
    rim_rgb = _rgb3(cfg.get('rim_rgb'), _lerp_rgb(base_rgb, hi_rgb, 0.45))
    fiber_dark_rgb = _rgb3(cfg.get('fiber_dark_rgb'), _lerp_rgb(shadow_rgb, base_rgb, 0.35))
    fiber_light_rgb = _rgb3(cfg.get('fiber_light_rgb'), _lerp_rgb(base_rgb, hi_rgb, 0.16))
    default_cel_mix = 0.80 if is_comb else float(cfg.get('highlight_emission', 0.26))
    return {
        'mode': 'anime_comb' if is_comb else 'strand_uv',
        'base_rgb': base_rgb,
        'edge_ink_strength': max(0.0, min(1.0, float(cfg.get('edge_ink_strength', 0.0)))),
        'edge_ink_width': max(0.005, min(0.25, float(cfg.get('edge_ink_width', 0.07)))),
        'edge_ink_rgb': _rgb3(cfg.get('edge_ink_rgb'), _lerp_rgb((0.0, 0.0, 0.0), shadow_rgb, 0.40)),
        'shadow_rgb': shadow_rgb,
        'highlight_rgb': hi_rgb,
        'secondary_highlight_rgb': sec_hi_rgb,
        'rim_rgb': rim_rgb,
        'fiber_dark_rgb': fiber_dark_rgb,
        'fiber_light_rgb': fiber_light_rgb,
        'cel_emission_mix': max(0.0, min(0.95, float(cfg.get('cel_emission_mix', default_cel_mix)))),
        'bsdf_albedo_scale': max(0.15, min(1.2, float(cfg.get('bsdf_albedo_scale', 0.56 if is_comb else 1.0)))),
        'ao_distance_m': max(0.004, min(0.12, float(cfg.get('ao_distance_mm', 32.0)) * 0.001)),
        'ao_strength': max(0.0, min(1.0, float(cfg.get('ao_strength', 0.88 if is_comb else 0.0)))),
        'ao_low': max(0.0, min(0.8, float(cfg.get('ao_low', 0.28)))),
        'ao_high': max(0.2, min(1.0, float(cfg.get('ao_high', 0.88)))),
        'root_ao_strength': max(0.0, min(1.0, float(cfg.get('root_ao_strength', 0.68 if is_comb else 0.0)))),
        'tip_shadow_strength': max(0.0, min(1.0, float(cfg.get('tip_shadow_strength', 0.30 if is_comb else 0.0)))),
        'fiber_strength': max(0.0, min(0.75, float(cfg.get('fiber_strength', 0.20 if is_comb else 0.0)))),
        'fiber_scale_u': max(4.0, min(48.0, float(cfg.get('fiber_scale_u', 12.0)))),
        'comb_scale_u': max(0.6, min(10.0, float(cfg.get('comb_scale_u', 1.45)))),
        'comb_amplitude': max(0.02, min(0.35, float(cfg.get('comb_amplitude', 0.14)))),
        'half_vec_up': max(0.3, min(2.5, float(cfg.get('half_vec_up', 1.05)))),
        'highlight_z_center': max(0.25, min(0.90, float(cfg.get('highlight_z_center', 0.72)))),
        'highlight_z_width': max(0.05, min(0.35, float(cfg.get('highlight_z_width', 0.14)))),
        'highlight_v_center': max(0.12, min(0.75, float(cfg.get('highlight_v_center', 0.30)))),
        'highlight_v_width': max(0.03, min(0.20, float(cfg.get('highlight_v_width', 0.08)))),
        'parting_cutout_z': max(0.72, min(0.99, float(cfg.get('parting_cutout_z', 0.89)))),
        'secondary_highlight_strength': max(0.0, min(1.0, float(cfg.get('secondary_highlight_strength', 0.78)))),
        'curl_sheen_strength': max(0.0, min(0.95, float(cfg.get('curl_sheen_strength', 0.52)))),
        'rim_strength': max(0.0, min(0.85, float(cfg.get('rim_strength', 0.30)))),
    }


def _math(nt, op, a=None, b=None, clamp=False):
    n = nt.nodes.new('ShaderNodeMath')
    n.operation = op
    n.use_clamp = bool(clamp)
    if a is not None:
        if hasattr(a, 'node'):
            nt.links.new(a, n.inputs[0])
        else:
            n.inputs[0].default_value = float(a)
    if b is not None:
        if hasattr(b, 'node'):
            nt.links.new(b, n.inputs[1])
        else:
            n.inputs[1].default_value = float(b)
    return n.outputs['Value']


def _vmath(nt, op, a=None, b=None):
    n = nt.nodes.new('ShaderNodeVectorMath')
    n.operation = op
    if a is not None:
        if hasattr(a, 'node'):
            nt.links.new(a, n.inputs[0])
        else:
            n.inputs[0].default_value = tuple(map(float, a))
    if b is not None:
        if hasattr(b, 'node'):
            nt.links.new(b, n.inputs[1])
        else:
            n.inputs[1].default_value = tuple(map(float, b))
    return n.outputs['Value'] if op == 'DOT_PRODUCT' else n.outputs['Vector']


def _map_range(nt, val, fmin, fmax, tmin=0.0, tmax=1.0, clamp=True):
    n = nt.nodes.new('ShaderNodeMapRange')
    n.clamp = bool(clamp)
    nt.links.new(val, n.inputs[0])
    n.inputs[1].default_value = float(fmin)
    n.inputs[2].default_value = float(fmax)
    n.inputs[3].default_value = float(tmin)
    n.inputs[4].default_value = float(tmax)
    return n.outputs['Result']


def _mix_rgba(nt, fac, col_a, col_b, clamp=True):
    n = nt.nodes.new('ShaderNodeMix')
    n.data_type = 'RGBA'
    n.blend_type = 'MIX'
    n.clamp_factor = bool(clamp)
    if hasattr(fac, 'node'):
        nt.links.new(fac, n.inputs[0])
    else:
        n.inputs[0].default_value = float(fac)
    if hasattr(col_a, 'node'):
        nt.links.new(col_a, n.inputs[6])
    else:
        n.inputs[6].default_value = (*col_a[:3], 1.0)
    if hasattr(col_b, 'node'):
        nt.links.new(col_b, n.inputs[7])
    else:
        n.inputs[7].default_value = (*col_b[:3], 1.0)
    return n.outputs[2]


def _scale_rgba(nt, col_sock, factor):
    n = nt.nodes.new('ShaderNodeMix')
    n.data_type = 'RGBA'
    n.blend_type = 'MULTIPLY'
    n.inputs[0].default_value = 1.0
    nt.links.new(col_sock, n.inputs[6])
    n.inputs[7].default_value = (float(factor), float(factor), float(factor), 1.0)
    return n.outputs[2]


def build_anime_hair_cel_material(head_frame, style_cfg=None, track_id=None):
    """Build procedural Genshin/HSR-grade anime cel hair shader with painterly comb-broken halo & AO."""
    import bpy

    p = parse_anime_hair_shader_cfg(style_cfg)
    mat_name = 'Angelo_Hair_Anime_Comb_Cel' if p['mode'] == 'anime_comb' else 'Angelo_Hair_Strand_Cel'
    mat = bpy.data.materials.new(mat_name)
    if callable(track_id):
        track_id(mat)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new('ShaderNodeOutputMaterial')
    bsdf = nt.nodes.new('ShaderNodeBsdfPrincipled')
    bsdf.inputs['Roughness'].default_value = 0.88 if p['mode'] == 'anime_comb' else 0.84
    if 'Specular IOR Level' in bsdf.inputs:
        bsdf.inputs['Specular IOR Level'].default_value = 0.06 if p['mode'] == 'anime_comb' else 0.10

    uv = nt.nodes.new('ShaderNodeUVMap')
    sep_uv = nt.nodes.new('ShaderNodeSeparateXYZ')
    nt.links.new(uv.outputs['UV'], sep_uv.inputs['Vector'])
    u_sock, v_sock = sep_uv.outputs['X'], sep_uv.outputs['Y']

    if p['mode'] == 'strand_uv':
        u_sin = _math(nt, 'SINE', _math(nt, 'MULTIPLY', u_sock, 6.283185))
        v_mod = _math(nt, 'ADD', v_sock, _math(nt, 'MULTIPLY', u_sin, 0.032))
        v_ctr, v_hw = p['highlight_v_center'], p['highlight_v_width']
        ramp = nt.nodes.new('ShaderNodeValToRGB')
        elts = ramp.color_ramp.elements
        elts[0].position = 0.05; elts[0].color = (*p['shadow_rgb'], 1.0)
        elts[1].position = max(0.08, v_ctr - v_hw); elts[1].color = (*p['base_rgb'], 1.0)
        e2 = elts.new(v_ctr); e2.color = (*p['highlight_rgb'], 1.0)
        e3 = elts.new(min(0.84, v_ctr + v_hw)); e3.color = (*p['base_rgb'], 1.0)
        e4 = elts.new(0.88); e4.color = (*p['shadow_rgb'], 1.0)
        nt.links.new(v_mod, ramp.inputs['Fac'])
        final_col = ramp.outputs['Color']
    else:
        # 1. Head-dome radial elevation & view-aligned top-biased half-vector H (HoYoverse cel lighting).
        center = head_frame['center']
        rz = max(float(head_frame['radii'][2]), 1e-4)
        geom = nt.nodes.new('ShaderNodeNewGeometry')
        dome_dir = _vmath(nt, 'NORMALIZE', _vmath(nt, 'SUBTRACT', geom.outputs['Position'], (center[0], center[1], center[2] + rz * 0.06)))
        sep_d = nt.nodes.new('ShaderNodeSeparateXYZ')
        nt.links.new(dome_dir, sep_d.inputs['Vector'])
        z_dome = sep_d.outputs['Z']

        # View vector V = Incoming (always points toward camera across all 360 deg!), H = normalize(V + (0,0,k))
        half_v = _vmath(nt, 'NORMALIZE', _vmath(nt, 'ADD', geom.outputs['Incoming'], (0.0, 0.0, p['half_vec_up'])))
        ndoth = _vmath(nt, 'DOT_PRODUCT', geom.outputs['Normal'], half_v)
        ndotv = _vmath(nt, 'DOT_PRODUCT', geom.outputs['Normal'], geom.outputs['Incoming'])
        sep_n = nt.nodes.new('ShaderNodeSeparateXYZ')
        nt.links.new(geom.outputs['Normal'], sep_n.inputs['Vector'])
        norm_z = sep_n.outputs['Z']

        rand_s = nt.nodes.new('ShaderNodeObjectInfo').outputs['Random']

        # 2. Raytraced 3D Ambient Occlusion + underside cel shadow + velvety parting-root darkening.
        ao_node = nt.nodes.new('ShaderNodeAmbientOcclusion')
        ao_node.samples = 8
        ao_node.inside = False
        ao_node.inputs[1].default_value = p['ao_distance_m']
        ao_lit = _map_range(nt, ao_node.outputs['AO'], p['ao_low'], p['ao_high'], 0.0, 1.0, clamp=True)
        ao_sh = _math(nt, 'MULTIPLY', _math(nt, 'SUBTRACT', 1.0, ao_lit, clamp=True), p['ao_strength'], clamp=True)
        # Curl underside shadow (surfaces facing downward below N.z < -0.10 drop cleanly into shadow_rgb!)
        under_sh = _math(nt, 'MULTIPLY', _map_range(nt, norm_z, -0.52, -0.05, 1.0, 0.0, clamp=True), 0.72, clamp=True)
        root_v_sh = _math(nt, 'MULTIPLY', _map_range(nt, v_sock, 0.0, 0.13, 1.0, 0.0, clamp=True), p['root_ao_strength'], clamp=True)
        zenith_sh = _math(nt, 'MULTIPLY', _map_range(nt, z_dome, p['parting_cutout_z'] - 0.03, 0.995, 0.0, 1.0, clamp=True), p['root_ao_strength'] * 0.62, clamp=True)
        tip_sh = _math(nt, 'MULTIPLY', _map_range(nt, v_sock, 0.80, 1.0, 0.0, 1.0, clamp=True), p['tip_shadow_strength'], clamp=True)
        comb_sh = _math(nt, 'MAXIMUM', ao_sh, _math(nt, 'MAXIMUM', under_sh, _math(nt, 'MAXIMUM', root_v_sh, _math(nt, 'MAXIMUM', zenith_sh, tip_sh, clamp=True), clamp=True), clamp=True), clamp=True)

        # 3. Delicate along-strand silk fiber micro-streaks (UV.X stretched noise, subtle painterly texture).
        u_rand = _math(nt, 'ADD', u_sock, _math(nt, 'MULTIPLY', rand_s, 1.73))
        fib_vec = nt.nodes.new('ShaderNodeCombineXYZ')
        nt.links.new(_math(nt, 'MULTIPLY', u_rand, p['fiber_scale_u']), fib_vec.inputs['X'])
        nt.links.new(_math(nt, 'MULTIPLY', v_sock, 1.15), fib_vec.inputs['Y'])
        nt.links.new(_math(nt, 'MULTIPLY', rand_s, 3.7), fib_vec.inputs['Z'])
        fib_n = nt.nodes.new('ShaderNodeTexNoise')
        fib_n.inputs[2].default_value = 1.0; fib_n.inputs[3].default_value = 1.5; fib_n.inputs[4].default_value = 0.45
        nt.links.new(fib_vec.outputs['Vector'], fib_n.inputs[0])
        fib_d = _math(nt, 'MULTIPLY', _map_range(nt, fib_n.outputs['Fac'], 0.25, 0.48, 1.0, 0.0, clamp=True), p['fiber_strength'], clamp=True)
        fib_l = _math(nt, 'MULTIPLY', _map_range(nt, fib_n.outputs['Fac'], 0.56, 0.80, 0.0, 1.0, clamp=True), p['fiber_strength'] * 0.70, clamp=True)
        base_fib = _mix_rgba(nt, fib_l, _mix_rgba(nt, fib_d, p['base_rgb'], p['fiber_dark_rgb']), p['fiber_light_rgb'])
        shaded_base = _mix_rgba(nt, comb_sh, base_fib, p['shadow_rgb'])

        # 4. Painterly chunky comb-broken angel-ring halo (2-3 bold anime teeth per lock, NOT fine pinstripes!).
        comb_vec = nt.nodes.new('ShaderNodeCombineXYZ')
        nt.links.new(u_rand, comb_vec.inputs['X'])
        nt.links.new(_math(nt, 'MULTIPLY', v_sock, 0.12), comb_vec.inputs['Y'])
        nt.links.new(_math(nt, 'MULTIPLY', rand_s, 2.3), comb_vec.inputs['Z'])
        wave = nt.nodes.new('ShaderNodeTexWave')
        wave.wave_type = 'BANDS'; wave.bands_direction = 'X'; wave.wave_profile = 'SIN'
        wave.inputs[1].default_value = p['comb_scale_u']; wave.inputs[2].default_value = 0.55; wave.inputs[3].default_value = 1.0
        nt.links.new(comb_vec.outputs['Vector'], wave.inputs[0])
        broad_n = nt.nodes.new('ShaderNodeTexNoise')
        broad_n.inputs[2].default_value = p['comb_scale_u'] * 1.65; broad_n.inputs[3].default_value = 1.0; broad_n.inputs[4].default_value = 0.35
        nt.links.new(comb_vec.outputs['Vector'], broad_n.inputs[0])

        tooth_mix = _math(nt, 'ADD', _math(nt, 'MULTIPLY', wave.outputs['Factor'], 0.62), _math(nt, 'MULTIPLY', broad_n.outputs['Fac'], 0.38))
        tooth_off = _math(nt, 'MULTIPLY', _math(nt, 'SUBTRACT', tooth_mix, 0.5), p['comb_amplitude'])

        # Blend head-dome shoulder arch (z_dome ~ 0.68) with view-aligned curvature (ndoth) for cohesive 360 halo!
        halo_coord = _math(nt, 'ADD', _math(nt, 'ADD', _math(nt, 'MULTIPLY', z_dome, 0.68), _math(nt, 'MULTIPLY', _map_range(nt, ndoth, 0.50, 1.0, 0.20, 0.92, clamp=True), 0.32)), tooth_off)
        dist = _math(nt, 'ABSOLUTE', _math(nt, 'SUBTRACT', halo_coord, p['highlight_z_center']))
        hw = p['highlight_z_width']

        # Keep parting zenith & occluded under-locks cleanly dark (strand-perturbed so overhead view has organic radial streaks, never a hard circular donut hole!).
        z_part = _math(nt, 'ADD', z_dome, _math(nt, 'MULTIPLY', tooth_off, 0.85))
        part_guard = _math(nt, 'MULTIPLY', _map_range(nt, z_part, p['parting_cutout_z'] - 0.09, p['parting_cutout_z'] + 0.06, 1.0, 0.0, clamp=True), _map_range(nt, v_sock, 0.02, 0.10, 0.0, 1.0, clamp=True), clamp=True)
        ao_hi_gate = _map_range(nt, ao_lit, 0.22, 0.60, 0.0, 1.0, clamp=True)
        upper_zone = _map_range(nt, z_dome, 0.24, 0.44, 0.0, 1.0, clamp=True)
        hi_gate = _math(nt, 'MULTIPLY', _math(nt, 'MULTIPLY', part_guard, ao_hi_gate, clamp=True), upper_zone, clamp=True)

        # Tier 1: broad warm secondary highlight shoulder band
        sec_band = _map_range(nt, dist, hw * 0.66, hw * 1.42, 1.0, 0.0, clamp=True)
        sec_fac = _math(nt, 'MULTIPLY', _math(nt, 'MULTIPLY', sec_band, hi_gate, clamp=True), p['secondary_highlight_strength'], clamp=True)
        col_mid = _mix_rgba(nt, sec_fac, shaded_base, p['secondary_highlight_rgb'])

        # Tier 2: crisp stepped chunky comb-tooth bright anime highlight petals!
        pri_band = _map_range(nt, dist, hw * 0.42, hw * 0.68, 1.0, 0.0, clamp=True)
        comb_gate = _map_range(nt, tooth_mix, 0.30, 0.44, 0.0, 1.0, clamp=True)
        pri_fac = _math(nt, 'MULTIPLY', _math(nt, 'MULTIPLY', pri_band, comb_gate, clamp=True), hi_gate, clamp=True)
        col_hi = _mix_rgba(nt, pri_fac, col_mid, p['highlight_rgb'])

        # 5. Glossy lower-curl belly catchlights (strand-modulated ndoth on curved mid/lower bob locks!).
        lower_zone = _map_range(nt, z_dome, 0.36, 0.02, 0.0, 1.0, clamp=True)
        belly_spec = _map_range(nt, ndoth, 0.72, 0.92, 0.0, 1.0, clamp=True)
        curl_strand = _map_range(nt, tooth_mix, 0.18, 0.72, 0.45, 1.0, clamp=True)
        curl_fac = _math(nt, 'MULTIPLY', _math(nt, 'MULTIPLY', _math(nt, 'MULTIPLY', lower_zone, belly_spec, clamp=True), curl_strand, clamp=True), _math(nt, 'MULTIPLY', ao_hi_gate, p['curl_sheen_strength'], clamp=True), clamp=True)
        col_curl = _mix_rgba(nt, curl_fac, col_hi, p['secondary_highlight_rgb'])

        # 6. Warm Fresnel outer silhouette rim catchlight (gives silky anime edge glow on outer arches!).
        fresnel = _map_range(nt, _math(nt, 'SUBTRACT', 1.0, _math(nt, 'ABSOLUTE', ndotv), clamp=True), 0.56, 0.86, 0.0, 1.0, clamp=True)
        rim_zone = _map_range(nt, z_dome, -0.35, 0.25, 0.35, 1.0, clamp=True)
        rim_fac = _math(nt, 'MULTIPLY', _math(nt, 'MULTIPLY', fresnel, rim_zone, clamp=True), _math(nt, 'MULTIPLY', ao_hi_gate, p['rim_strength'], clamp=True), clamp=True)
        final_col = _mix_rgba(nt, rim_fac, col_curl, p['rim_rgb'])

    if p['edge_ink_strength'] > 0.0:
        # U runs across a lock, so the painted edge narrows with the tip in every view.
        # Sheets pack multiple strands into one UV span. Preserve the paint UV map.
        count = nt.nodes.new('ShaderNodeAttribute')
        count.attribute_type = 'OBJECT'
        count.attribute_name = 'angelo_sheet_strands'
        repeats = _math(nt, 'MAXIMUM', count.outputs['Fac'], 1.0)
        strand_u = _math(nt, 'FRACT', _math(nt, 'MULTIPLY', repeats, u_sock))
        edge_dist = _math(nt, 'MINIMUM', strand_u, _math(nt, 'SUBTRACT', 1.0, strand_u))
        width = p['edge_ink_width']
        ink = _map_range(nt, edge_dist, width * 0.24, width, p['edge_ink_strength'], 0.0, clamp=True)
        split = nt.nodes.new('ShaderNodeAttribute')
        split.attribute_type = 'OBJECT'
        split.attribute_name = 'angelo_sheet_split'
        # The crown is welded. Bring the seams in as the tips separate.
        free_end = _math(nt, 'SUBTRACT', v_sock, split.outputs['Fac'])
        fade = _map_range(nt, free_end, -0.16, 0.05, 0.0, 1.0, clamp=True)
        final_col = _mix_rgba(nt, _math(nt, 'MULTIPLY', ink, fade), final_col, p['edge_ink_rgb'])

    bsdf_col = _scale_rgba(nt, final_col, p['bsdf_albedo_scale']) if abs(p['bsdf_albedo_scale'] - 1.0) > 1e-4 else final_col
    nt.links.new(bsdf_col, bsdf.inputs['Base Color'])
    em = nt.nodes.new('ShaderNodeEmission')
    em.inputs['Strength'].default_value = 1.0 if p['mode'] == 'anime_comb' else 0.88
    nt.links.new(final_col, em.inputs['Color'])
    mix = nt.nodes.new('ShaderNodeMixShader')
    mix.inputs['Fac'].default_value = p['cel_emission_mix']
    nt.links.new(bsdf.outputs['BSDF'], mix.inputs[1])
    nt.links.new(em.outputs['Emission'], mix.inputs[2])
    out.target = 'CYCLES'
    out.name = out.label = 'Material Output (Cycles)'
    out.is_active_output = True
    nt.links.new(mix.outputs['Shader'], out.inputs['Surface'])

    # EEVEE output: Blender 5.3 AngeloNPRStylized per-light node group with real shadows, glossy & directional rim.
    from .anime_npr_shader_group import (
        NPR_GROUP_NAME,
        default_terminator_linear,
        get_or_create_npr_node_group,
        instantiate_npr_group,
    )
    sh_rgba = (*p['shadow_rgb'], 1.0)
    hi_rgba = (*p['highlight_rgb'], 1.0)
    rim_rgba = (*p['rim_rgb'], 1.0)
    base_rgba = (*p['base_rgb'], 1.0)
    ng = get_or_create_npr_node_group(None)
    if callable(track_id):
        track_id(ng)
    npr = instantiate_npr_group(
        nt, None,
        values={
            'Shadow Color': sh_rgba,
            'Shadow Floor': 0.72,
            'AO Factor': 1.0,
            'Shadow Threshold': 0.66,
            'Shadow Softness': 0.035,
            'Midtone Threshold': 0.82,
            'Midtone Strength': 0.24,
            'Terminator Color': default_terminator_linear(base_rgba, sh_rgba),
            'Terminator Width': 0.06,
            'Terminator Strength': 0.28,
            'Cast Shadow Softness': 0.04,
            'Cast Shadow Threshold': 0.45,
            'Cast Shadow Crispness': 0.82,
            'Specular Color': hi_rgba,
            'Specular Strength': 0.24,
            'Specular Roughness': 0.26,
            'Specular Threshold': 0.48,
            'Specular Softness': 0.06,
            'Rim Color': rim_rgba,
            'Rim Strength': min(0.55, max(0.0, float(p['rim_strength']) * 1.1)),
            'Rim Threshold': 0.66,
            'Rim Softness': 0.06,
            'Rim Light Gating': 0.82,
        },
        links={'Base Color': final_col},
        location=(420, 260),
        name=NPR_GROUP_NAME,
    )
    out_eevee = nt.nodes.new('ShaderNodeOutputMaterial')
    out_eevee.name = out_eevee.label = 'Material Output (EEVEE)'
    out_eevee.target = 'EEVEE'
    out_eevee.is_active_output = True
    out_eevee.location = (760, 260)
    nt.links.new(npr.outputs['Shader'], out_eevee.inputs['Surface'])
    from . import material_display_sync
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat
