# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed native Wave 4 anime character production action specs (pure Python, no bpy).

Defines the 6 deferred staged anime character pipeline operations:
- ``anime_character_base``: parametric clean-quad anime head + stylized body with landmarks
- ``anime_eye_kit``: layered parallax anime eyes, sculpted lashes, brows & mouth interior
- ``anime_hair_style``: fitted haircuts and custom locks with strand-aligned UVs
- ``anime_face_sdf_shader``: Genshin/Star-Rail face shadow SDF map + EEVEE/Cycles node group
- ``anime_garment_fit``: BVH-cleared starter/custom garment conform + weights + body mask + SK sync
- ``anime_character_check``: quantitative read-only anime character QC verification receipt
"""

import math

from .action_schema_types import (
    ALIAS,
    ANGLES,
    NULLABLE_POINTER,
    POINTER,
    SCALE,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
    vector,
)

from .studios.parametric_character.spec import (
    FACE_CURVE_ITEM_SCHEMA,
    FACE_CURVE_PRESETS,
    PUPIL_SHAPES,
)

RGBA = lambda default: array(number(0, 1), 4, 4, default)  # noqa: E731
NULLABLE_RGBA = nullable(array(number(0, 1), 4, 4))

CHAR_STYLES = ('GENSHIN_TALL', 'GENSHIN_MEDIUM', 'SHONEN', 'SHOJO', 'CHIBI')
BODY_TYPES = ('FEMALE', 'MALE', 'NEUTRAL')
CHAR_PARTS = ('FULL_BODY', 'HEAD_ONLY')
CHAR_POSES = ('A_POSE', 'T_POSE')

EYE_SHAPES = ('ROUND', 'ALMOND', 'CAT', 'STAR', 'DROOPY')
HIGHLIGHT_STYLES = ('ROUND', 'STAR', 'HEART', 'DUAL')

BANGS_STYLES = ('M_BANGS', 'SIDE_SWEEP', 'STRAIGHT_HIME', 'CENTER_PART', 'CURTAIN', 'SPIKY',
                'NONE', 'COVER_LEFT', 'COVER_RIGHT')
SHORT_CUTS = ('BUZZ', 'CROP', 'SPIKY_SHONEN', 'CURLY_TOP')
BACK_HAIR_STYLES = (
    'SHORT_BOB', 'MEDIUM_LAYERED', 'LONG_STRAIGHT', 'HIGH_PONYTAIL', 'TWINTAILS',
    'HIME_CUT', 'WOLF_CUT', 'HALF_UP', *SHORT_CUTS, 'CUSTOM',
)
SIDE_LOCK_STYLES = ('NONE', 'SHORT', 'MEDIUM', 'LONG')

GARMENT_PRESETS = (
    'PLEATED_SKIRT', 'TUNIC_TOP', 'JACKET_COAT', 'FITTED_PANTS',
    'SLEEVELESS_DRESS', 'COLLAR_RIBBON', 'BOOTS',
)

# Canonical proportional presets: (heads_ratio, default_height_m)
STYLE_PROPORTIONS = {
    'GENSHIN_TALL': (6.8, 1.72),
    'GENSHIN_MEDIUM': (6.0, 1.58),
    'SHONEN': (6.3, 1.68),
    'SHOJO': (6.5, 1.62),
    'CHIBI': (2.8, 0.95),
}

ANIME_CHARACTER_BASE_SCHEMA = obj({
    'style': enum(CHAR_STYLES, 'GENSHIN_MEDIUM'),
    'body_type': enum(BODY_TYPES, 'FEMALE'),
    'part': enum(CHAR_PARTS, 'FULL_BODY'),
    'pose': enum(CHAR_POSES, 'A_POSE'),
    'height_m': nullable(number(0.4, 2.5)),
    'eye_scale': number(0.6, 1.5, 1.0),
    'chin_sharpness': number(0.0, 1.0, 0.55),
    'cheek_fullness': number(0.0, 1.0, 0.5),
    'nose_height': number(0.0, 1.0, 0.4),
    'shoulder_width': number(0.7, 1.4, 1.0),
    'waist_ratio': number(0.65, 1.35, 1.0),
    'hip_ratio': number(0.75, 1.35, 1.0),
    'bust_size': number(0.0, 1.0, 0.35),
    'leg_ratio': number(0.85, 1.2, 1.0),
    'name': text(64, default='AnimeCharacter'),
    'alias': ALIAS,
    'location': vector([0, 0, 0]),
    'rotation': ANGLES,
    'rotation_deg': nullable(vector(limit=3600.0)),
    'scale': SCALE,
    'skin_color': RGBA([0.98, 0.85, 0.78, 1.0]),
    'subdiv_levels': integer(0, 2, 1),
})

ANIME_EYE_KIT_SCHEMA = obj({
    'eye_shape': enum(EYE_SHAPES, 'ALMOND'),
    'iris_color': RGBA([0.18, 0.42, 0.88, 1.0]),
    'iris_secondary_color': RGBA([0.48, 0.86, 1.0, 1.0]),
    'sclera_color': RGBA([0.99, 0.98, 0.99, 1.0]),
    'lash_color': RGBA([0.08, 0.05, 0.08, 1.0]),
    'brow_color': RGBA([0.22, 0.16, 0.20, 1.0]),
    'highlight_style': enum(HIGHLIGHT_STYLES, 'DUAL'),
    'eye_scale': number(0.6, 1.5, 1.0),
    'brow_angle_deg': number(-25.0, 25.0, -4.0),
    'include_mouth_interior': boolean(True),
    'face_curve_preset': enum(FACE_CURVE_PRESETS, 'NONE'),
    'face_curves_mm': array(FACE_CURVE_ITEM_SCHEMA, 0, 24, []),
    'pupil_shape': enum(PUPIL_SHAPES, 'CIRCLE'),
    'name_prefix': text(48, default='AnimeEyeKit'),
    'alias': ALIAS,
})

# Coordinates are relative to the head centre, in units of its local X/Y/Z radii.
HAIR_GUIDE = obj({
    'points': array(vector(limit=12), 2, 32),
    'width': number(0.01, 1.5, 0.27),
    'thickness': number(0.005, 0.8, 0.11),
    'tip': number(0.025, 1.0, 0.08),
    'roll': number(-180, 180, 0),
    'region': enum(('back', 'bangs', 'side_l', 'side_r'), 'back'),
}, required=('points',))

ANIME_HAIR_STYLE_SCHEMA = obj({
    'guides': array(HAIR_GUIDE, 0, 96, []),
    'scalp_cap': boolean(True),
    'fringe_length': number(0.4, 1.6, 1.0),
    'bangs': enum((*BANGS_STYLES, 'AUTO'), 'AUTO'),
    'back_style': enum(BACK_HAIR_STYLES, 'MEDIUM_LAYERED'),
    'side_locks': enum((*SIDE_LOCK_STYLES, 'AUTO'), 'AUTO'),
    'ahoge': boolean(False),
    'length': number(0.3, 2.0, 1.0),
    'volume': number(0.5, 1.8, 1.0),
    'strand_count': integer(8, 64, 24),
    'curl': number(-1.0, 1.0, 0.15),
    'clearance_mm': number(0.5, 15.0, 2.5),
    'seed': integer(0, 2147483647, 42),
    'hair_color': RGBA([0.18, 0.24, 0.52, 1.0]),
    'tip_color': NULLABLE_RGBA,
    'angel_ring_strength': number(0.0, 1.0, 0.65),
    'create_physics_bones': boolean(False),
    'name': text(64, default='AnimeHair'),
    'alias': ALIAS,
})

ANIME_FACE_SDF_SHADER_SCHEMA = obj({
    'skin_color': RGBA([0.98, 0.85, 0.78, 1.0]),
    'shadow_color': RGBA([0.82, 0.62, 0.62, 1.0]),
    'blush_color': RGBA([0.96, 0.56, 0.58, 1.0]),
    'blush_strength': number(0.0, 1.0, 0.35),
    'shadow_softness': number(0.005, 0.25, 0.015),
    'rim_color': RGBA([1.0, 0.96, 0.92, 1.0]),
    'rim_strength': number(0.0, 1.0, 0.25),
    'light_azimuth_deg': number(-180.0, 180.0, 35.0),
    'light_elevation_deg': number(-90.0, 90.0, 25.0),
    'sdf_resolution': integer(128, 1024, 256),
    'multi_elevation': boolean(True),
    'look_preset': enum(('CEL', 'TOUMEIKAN'), 'CEL'),
    'light_target': NULLABLE_POINTER,
})

ANIME_GARMENT_FIT_SCHEMA = obj({
    'garment_preset': nullable(enum(GARMENT_PRESETS)),
    'garment_object': NULLABLE_POINTER,
    'color': RGBA([0.16, 0.22, 0.42, 1.0]),
    'secondary_color': RGBA([0.96, 0.94, 0.90, 1.0]),
    'clearance_mm': number(0.5, 20.0, 3.0),
    'hem_length': number(0.5, 1.6, 1.0),
    'pleat_count': integer(8, 32, 18),
    'transfer_weights': boolean(True),
    'mask_covered_body': boolean(True),
    'sync_shape_keys': boolean(True),
    'name': text(64, default='AnimeGarment'),
    'alias': ALIAS,
})

ANIME_CHARACTER_CHECK_SCHEMA = obj({
    'eyes': array(POINTER, 0, 16, []),
    'hair': array(POINTER, 0, 16, []),
    'garments': array(POINTER, 0, 32, []),
})

ANIME_CHAR_SCHEMAS = {
    'anime_character_base': ANIME_CHARACTER_BASE_SCHEMA,
    'anime_eye_kit': ANIME_EYE_KIT_SCHEMA,
    'anime_hair_style': ANIME_HAIR_STYLE_SCHEMA,
    'anime_face_sdf_shader': ANIME_FACE_SDF_SHADER_SCHEMA,
    'anime_garment_fit': ANIME_GARMENT_FIT_SCHEMA,
    'anime_character_check': ANIME_CHARACTER_CHECK_SCHEMA,
}

ANIME_CHAR_CREATE_KINDS = frozenset({'anime_character_base'})

ANIME_CHAR_MUTATIONS = {
    'anime_character_base': ('object', 'mesh', 'materials', 'node_groups'),
    'anime_eye_kit': ('object',),
    'anime_hair_style': ('object', 'materials', 'node_groups'),
    'anime_face_sdf_shader': ('object', 'mesh', 'materials', 'node_groups'),
    'anime_garment_fit': ('object', 'mesh', 'modifiers', 'vertex_groups', 'materials', 'node_groups'),
    'anime_character_check': (),
}

ANIME_CHAR_CREATES = {
    'anime_character_base': ['object', 'mesh', 'material', 'node_group'],
    'anime_eye_kit': ['object', 'mesh', 'material'],
    'anime_hair_style': ['object', 'mesh', 'material', 'node_group'],
    'anime_face_sdf_shader': ['material', 'node_group', 'image'],
    'anime_garment_fit': ['object', 'mesh', 'material', 'node_group'],
    'anime_character_check': [],
}

ANIME_CHAR_GEOMETRY_KEEPS = frozenset({
    'anime_character_base',
    'anime_eye_kit',
    'anime_hair_style',
    'anime_face_sdf_shader',
    'anime_garment_fit',
    'anime_character_check',
})

ANIME_CHAR_NOTES = {
    'anime_character_base': (
        "anime_character_base: generates a clean-quad (>=95% quads), symmetric, manifold anime character base "
        "(GENSHIN_TALL/GENSHIN_MEDIUM/SHONEN/SHOJO/CHIBI, FEMALE/MALE/NEUTRAL, FULL_BODY/HEAD_ONLY, A_POSE/T_POSE) "
        "with parametric body/face sliders, non-overlapping face-priority UVMap, and exact angelo_anime_landmarks."
    ),
    'anime_eye_kit': (
        "anime_eye_kit: snaps curved recessed sclera, parallax procedural anime iris (ROUND/ALMOND/CAT/STAR/DROOPY, "
        "highlights ROUND/STAR/HEART/DUAL, pupil_shape CIRCLE/STAR/HEART/DIAMOND), sculpted 3D lashes/eyelid crease, "
        "expressive brows, optional art-traced 2D mm face_curve_preset/face_curves_mm (barycentric Darboux anchored), "
        "and mouth interior onto target via angelo_anime_landmarks with zero skin clipping."
    ),
    'anime_hair_style': (
        "anime_hair_style: choose back_style BUZZ/CROP/SPIKY_SHONEN/CURLY_TOP for short cuts, SHORT_BOB for "
        "chin length. bangs NONE or COVER_LEFT/COVER_RIGHT (wearer's eye), fringe_length independent of length. "
        "Use CUSTOM with guides or add guides to any cut. Each guide has root-to-tip points in head radii "
        "from head center (+X wearer left, -Y front, +Z up), width/thickness in X radii, tip fraction, roll degrees. "
        "Optional physics bones, ombre and scalp clearance."
    ),
    'anime_face_sdf_shader': (
        "anime_face_sdf_shader: generates a smooth bilaterally symmetric 3-elevation RGB-packed 2D anime Face Shadow "
        "SDF map (R=eye-level, G=overhead, B=under-lit; mirrored across U=0.5 for left/right light) packed into a "
        "single Blender Image and wired into an EEVEE+Cycles Shader Node Group with cheek/nose-bridge blush, "
        "ridge-safe Fresnel rim, CEL/TOUMEIKAN look presets, and optional live light_target tracking."
    ),
    'anime_garment_fit': (
        "anime_garment_fit: fits either a garment_preset (PLEATED_SKIRT/TUNIC_TOP/JACKET_COAT/FITTED_PANTS/"
        "SLEEVELESS_DRESS/COLLAR_RIBBON/BOOTS) or an existing custom garment_object (mutually exclusive) onto target "
        "with BVH zero-clipping clearance, optional weight transfer, non-destructive angelo_covered Mask, and SK sync."
    ),
    'anime_character_check': (
        "anime_character_check: read-only quantitative anime QC verifier returning head_to_body_ratio, quad_ratio, "
        "is_manifold, outward_normals_ok, uv_coverage_ok, eye_symmetry_error_mm, hair_face_penetration_mm, "
        "garment_poke_through_ratio, face_normal_smoothness, pass, and issues."
    ),
}

ANIME_CHAR_ERGONOMIC_ENUMS = {
    'anime_character_base': {
        'style': frozenset(CHAR_STYLES),
        'body_type': frozenset(BODY_TYPES),
        'part': frozenset(CHAR_PARTS),
        'pose': frozenset(CHAR_POSES),
    },
    'anime_eye_kit': {
        'eye_shape': frozenset(EYE_SHAPES),
        'highlight_style': frozenset(HIGHLIGHT_STYLES),
        'face_curve_preset': frozenset(FACE_CURVE_PRESETS),
        'pupil_shape': frozenset(PUPIL_SHAPES),
    },
    'anime_hair_style': {
        'bangs': frozenset((*BANGS_STYLES, 'AUTO')),
        'back_style': frozenset(BACK_HAIR_STYLES),
        'side_locks': frozenset((*SIDE_LOCK_STYLES, 'AUTO')),
    },
    'anime_face_sdf_shader': {
        'look_preset': frozenset(('CEL', 'TOUMEIKAN')),
    },
    'anime_garment_fit': {
        'garment_preset': frozenset(GARMENT_PRESETS),
    },
}

ANIME_CHAR_RGBA_FIELDS = {
    'anime_character_base': ('skin_color',),
    'anime_eye_kit': ('iris_color', 'iris_secondary_color', 'sclera_color', 'lash_color', 'brow_color'),
    'anime_hair_style': ('hair_color', 'tip_color'),
    'anime_face_sdf_shader': ('skin_color', 'shadow_color', 'blush_color', 'rim_color'),
    'anime_garment_fit': ('color', 'secondary_color'),
}


def canonical_anime_garment_fit(result, _raw):
    params = result['parameters']
    preset = params['garment_preset']
    g_obj = params['garment_object']
    if (preset is None) == (g_obj is None):
        raise ValueError(
            'anime_garment_fit requires exactly one of garment_preset or garment_object (mutually exclusive)'
        )
    if g_obj is not None and g_obj == result['target']:
        raise ValueError('anime_garment_fit garment_object cannot be the target body itself')


def canonical_anime_face_sdf_shader(result, _raw):
    light_ref = result['parameters']['light_target']
    if light_ref is not None and light_ref == result['target']:
        raise ValueError('anime_face_sdf_shader light_target cannot be the target mesh itself')


def canonical_anime_character_check(result, _raw):
    params = result['parameters']
    target = result['target']
    for field in ('eyes', 'hair', 'garments'):
        if target in params[field]:
            raise ValueError(f'anime_character_check {field} must reference child/accessory objects, not target itself')


def canonical_anime_hair_style(result, _raw):
    params = result['parameters']
    style = params['back_style']
    bare = style in SHORT_CUTS or style == 'CUSTOM'
    if params['side_locks'] == 'AUTO':
        params['side_locks'] = 'NONE' if bare or style == 'SHORT_BOB' else 'MEDIUM'
    if params['bangs'] == 'AUTO':
        params['bangs'] = 'NONE' if bare else 'M_BANGS'
    if style == 'BUZZ' and not params['scalp_cap']:
        raise ValueError('anime_hair_style BUZZ requires scalp_cap')
    if style == 'CUSTOM' and not params['guides']:
        raise ValueError('anime_hair_style CUSTOM requires at least one root-to-tip guide')
    for guide in params['guides']:
        points = guide['points']
        if any(math.dist(a, b) < 1e-4 for a, b in zip(points, points[1:])):
            raise ValueError('anime_hair_style consecutive guide points must be distinct')


def anime_char_spec_rules():
    return {
        'anime_hair_style': canonical_anime_hair_style,
        'anime_garment_fit': canonical_anime_garment_fit,
        'anime_face_sdf_shader': canonical_anime_face_sdf_shader,
        'anime_character_check': canonical_anime_character_check,
    }


def anime_char_references(kind, params):
    if kind == 'anime_face_sdf_shader':
        return [params['light_target']] if params['light_target'] is not None else []
    if kind == 'anime_garment_fit':
        return [params['garment_object']] if params['garment_object'] is not None else []
    if kind == 'anime_character_check':
        return list(params['eyes']) + list(params['hair']) + list(params['garments'])
    return []


def anime_char_read_only_target(kind, params):
    if kind in {'anime_character_check', 'anime_eye_kit', 'anime_hair_style'}:
        return True
    if kind == 'anime_garment_fit' and not params.get('mask_covered_body', True):
        return True
    return False


def anime_char_resource_overrides(kind, params):
    if kind == 'anime_garment_fit' and not params['mask_covered_body']:
        return ['object'], []
    if kind == 'anime_character_check':
        return [], []
    return None, None


def anime_char_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind == 'anime_character_base':
        mult = 4 ** int(params['subdiv_levels'])
        base_f = 1100 if params['part'] == 'HEAD_ONLY' else 2600
        faces = base_f * mult
        return faces + 16, faces * 2, faces
    if kind == 'anime_eye_kit':
        faces = 720 if params['include_mouth_interior'] else 520
        if str(params.get('face_curve_preset') or 'NONE').upper() != 'NONE':
            faces += 640
        for c in params.get('face_curves_mm') or ():
            n_pts = max(2, len(c.get('points_mm') or ()))
            sides = 2 if c.get('mirror_x', True) else 1
            faces += sides * (4 * (4 * (n_pts - 1)) + 2)
        if str(params.get('pupil_shape') or 'CIRCLE').upper() != 'CIRCLE':
            faces += 64
        return v + faces + 32, e + faces * 2, f + faces
    if kind == 'anime_hair_style':
        strands = int(params['strand_count'])
        # Upper bounds in vertices. Closed quad shells have fewer faces than
        # vertices. The only open boundary is the scalp rim.
        style = params['back_style']
        total = 1700  # Cap and twelve whorl locks.
        total += 3100 if params['bangs'].startswith('COVER_') else 900
        total += 512 if params['side_locks'] != 'NONE' else 0
        total += 88 if params['ahoge'] else 0
        if style in ('CURLY_TOP', 'CROP', 'SPIKY_SHONEN'):
            rings = 22 if style == 'CURLY_TOP' else 11
            total += (3 * strands + 3) * rings * 8
        elif style == 'SHORT_BOB':
            locks = min(24, max(8, strands // 2))
            total += 42 * (5 * locks + 1) + 120 * locks
        elif style not in ('CUSTOM', 'BUZZ'):
            total += max(5200, (strands + 12) * 16 * 8)
        total += sum(len(g['points']) * 8 for g in params['guides'])
        return v + total, e + total * 2 + 24, f + total
    if kind == 'anime_garment_fit':
        faces = 1200 if params['garment_preset'] is not None else max(400, f)
        return v + faces + 32, e + faces * 2, f + faces
    return v, e, f
