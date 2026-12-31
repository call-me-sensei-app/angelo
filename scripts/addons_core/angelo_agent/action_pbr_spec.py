# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema, defaults and metadata for ``material_pbr_preset`` (pure Python, no bpy).

Provides 20 verified Blender 5.3 procedural PBR shader presets backed by Principled BSDF
and native procedural textures (Noise, Wave, Brick, Voronoi, Bump, Mix RGBA, LayerWeight)
with optional procedural weathering (``wear``), EEVEE Next raytraced refraction on
transmissive presets, and Solid-view display synchronization.
"""

from .action_schema_types import INDICES, array, enum, integer, nullable, number, obj, text
from .material_rules import ALSO
from .matsynth_pbr_spec import (
    CLOTH_FAMILY_ENUM,
    EARTH_TYPE_ENUM,
    MATSYNTH_PBR_PRESETS,
    SNOW_PRESET_ENUM,
    SOLID_FACE_MODES,
    SOLID_MATTER_ENUM,
)

PBR_PRESETS = (
    'STEEL_BRUSHED',
    'CHROME',
    'GOLD',
    'COPPER',
    'CAST_IRON',
    'GLASS_CLEAR',
    'GLASS_FROSTED',
    'WATER',
    'PLASTIC_GLOSSY',
    'PLASTIC_MATTE',
    'RUBBER',
    'CERAMIC',
    'WOOD',
    'STONE',
    'CONCRETE',
    'BRICK',
    'FABRIC',
    'LEATHER',
    'CAR_PAINT',
    'EMISSIVE_NEON',
)

TRANSMISSIVE_PRESETS = frozenset({'GLASS_CLEAR', 'GLASS_FROSTED', 'WATER'})

# Default physically grounded look-dev parameters for all 20 presets.
# Keys: color (RGBA), secondary (RGBA accent/grain/mortar/flake), metallic, roughness,
# bump_strength, ior, specular, transmission, coat_weight, coat_roughness, sheen_weight,
# anisotropic, emission_strength, pattern.
PBR_PRESET_SPECS = {
    'STEEL_BRUSHED': {
        'label': 'PBR_SteelBrushed', 'pattern': 'BRUSHED',
        'color': (0.62, 0.65, 0.68, 1.0), 'secondary': (0.46, 0.49, 0.52, 1.0),
        'metallic': 1.0, 'roughness': 0.28, 'bump_strength': 0.12,
        'ior': 1.5, 'specular': 0.5, 'transmission': 0.0,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.0,
        'anisotropic': 0.65, 'emission_strength': 0.0,
    },
    'CHROME': {
        'label': 'PBR_Chrome', 'pattern': 'MICRO_NOISE',
        'color': (0.88, 0.90, 0.92, 1.0), 'secondary': (0.80, 0.82, 0.85, 1.0),
        'metallic': 1.0, 'roughness': 0.04, 'bump_strength': 0.02,
        'ior': 1.5, 'specular': 0.6, 'transmission': 0.0,
        'coat_weight': 0.15, 'coat_roughness': 0.02, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'GOLD': {
        'label': 'PBR_Gold', 'pattern': 'MICRO_NOISE',
        'color': (0.94, 0.72, 0.24, 1.0), 'secondary': (0.82, 0.56, 0.16, 1.0),
        'metallic': 1.0, 'roughness': 0.16, 'bump_strength': 0.05,
        'ior': 1.5, 'specular': 0.55, 'transmission': 0.0,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.0,
        'anisotropic': 0.15, 'emission_strength': 0.0,
    },
    'COPPER': {
        'label': 'PBR_Copper', 'pattern': 'MICRO_NOISE',
        'color': (0.88, 0.44, 0.30, 1.0), 'secondary': (0.64, 0.30, 0.20, 1.0),
        'metallic': 1.0, 'roughness': 0.22, 'bump_strength': 0.08,
        'ior': 1.5, 'specular': 0.55, 'transmission': 0.0,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.0,
        'anisotropic': 0.2, 'emission_strength': 0.0,
    },
    'CAST_IRON': {
        'label': 'PBR_CastIron', 'pattern': 'PITTED_METAL',
        'color': (0.18, 0.18, 0.19, 1.0), 'secondary': (0.10, 0.10, 0.11, 1.0),
        'metallic': 0.92, 'roughness': 0.58, 'bump_strength': 0.35,
        'ior': 1.5, 'specular': 0.45, 'transmission': 0.0,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'GLASS_CLEAR': {
        'label': 'PBR_GlassClear', 'pattern': 'CLEAN',
        'color': (0.96, 0.99, 0.99, 1.0), 'secondary': (0.90, 0.96, 0.96, 1.0),
        'metallic': 0.0, 'roughness': 0.02, 'bump_strength': 0.0,
        'ior': 1.45, 'specular': 0.55, 'transmission': 1.0,
        'coat_weight': 0.1, 'coat_roughness': 0.01, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'GLASS_FROSTED': {
        'label': 'PBR_GlassFrosted', 'pattern': 'FROST',
        'color': (0.92, 0.96, 0.98, 1.0), 'secondary': (0.84, 0.90, 0.94, 1.0),
        'metallic': 0.0, 'roughness': 0.32, 'bump_strength': 0.12,
        'ior': 1.45, 'specular': 0.5, 'transmission': 0.95,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'WATER': {
        'label': 'PBR_Water', 'pattern': 'RIPPLE',
        'color': (0.78, 0.93, 0.96, 1.0), 'secondary': (0.55, 0.80, 0.88, 1.0),
        'metallic': 0.0, 'roughness': 0.02, 'bump_strength': 0.18,
        'ior': 1.333, 'specular': 0.55, 'transmission': 1.0,
        'coat_weight': 0.25, 'coat_roughness': 0.01, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'PLASTIC_GLOSSY': {
        'label': 'PBR_PlasticGlossy', 'pattern': 'MICRO_NOISE',
        'color': (0.78, 0.14, 0.14, 1.0), 'secondary': (0.66, 0.10, 0.10, 1.0),
        'metallic': 0.0, 'roughness': 0.14, 'bump_strength': 0.03,
        'ior': 1.46, 'specular': 0.55, 'transmission': 0.0,
        'coat_weight': 0.55, 'coat_roughness': 0.04, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'PLASTIC_MATTE': {
        'label': 'PBR_PlasticMatte', 'pattern': 'STIPPLE',
        'color': (0.26, 0.28, 0.31, 1.0), 'secondary': (0.20, 0.22, 0.24, 1.0),
        'metallic': 0.0, 'roughness': 0.62, 'bump_strength': 0.10,
        'ior': 1.46, 'specular': 0.45, 'transmission': 0.0,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'RUBBER': {
        'label': 'PBR_Rubber', 'pattern': 'STIPPLE',
        'color': (0.08, 0.08, 0.09, 1.0), 'secondary': (0.04, 0.04, 0.05, 1.0),
        'metallic': 0.0, 'roughness': 0.78, 'bump_strength': 0.16,
        'ior': 1.52, 'specular': 0.28, 'transmission': 0.0,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.15,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'CERAMIC': {
        'label': 'PBR_Ceramic', 'pattern': 'MICRO_NOISE',
        'color': (0.92, 0.90, 0.86, 1.0), 'secondary': (0.82, 0.79, 0.74, 1.0),
        'metallic': 0.0, 'roughness': 0.12, 'bump_strength': 0.04,
        'ior': 1.52, 'specular': 0.55, 'transmission': 0.0,
        'coat_weight': 0.85, 'coat_roughness': 0.03, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'WOOD': {
        'label': 'PBR_Wood', 'pattern': 'WOOD_GRAIN',
        'color': (0.42, 0.24, 0.12, 1.0), 'secondary': (0.22, 0.11, 0.05, 1.0),
        'metallic': 0.0, 'roughness': 0.46, 'bump_strength': 0.22,
        'ior': 1.5, 'specular': 0.42, 'transmission': 0.0,
        'coat_weight': 0.12, 'coat_roughness': 0.22, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'STONE': {
        'label': 'PBR_Stone', 'pattern': 'STONE_CRACK',
        'color': (0.46, 0.45, 0.42, 1.0), 'secondary': (0.28, 0.27, 0.25, 1.0),
        'metallic': 0.0, 'roughness': 0.72, 'bump_strength': 0.40,
        'ior': 1.52, 'specular': 0.35, 'transmission': 0.0,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'CONCRETE': {
        'label': 'PBR_Concrete', 'pattern': 'CONCRETE_MOTTLE',
        'color': (0.54, 0.54, 0.52, 1.0), 'secondary': (0.36, 0.36, 0.35, 1.0),
        'metallic': 0.0, 'roughness': 0.82, 'bump_strength': 0.30,
        'ior': 1.5, 'specular': 0.30, 'transmission': 0.0,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'BRICK': {
        'label': 'PBR_Brick', 'pattern': 'BRICK_MORTAR',
        'color': (0.52, 0.20, 0.13, 1.0), 'secondary': (0.66, 0.63, 0.58, 1.0),
        'metallic': 0.0, 'roughness': 0.74, 'bump_strength': 0.45,
        'ior': 1.5, 'specular': 0.32, 'transmission': 0.0,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'FABRIC': {
        'label': 'PBR_Fabric', 'pattern': 'WEAVE',
        'color': (0.24, 0.32, 0.46, 1.0), 'secondary': (0.16, 0.22, 0.34, 1.0),
        'metallic': 0.0, 'roughness': 0.88, 'bump_strength': 0.24,
        'ior': 1.5, 'specular': 0.22, 'transmission': 0.0,
        'coat_weight': 0.0, 'coat_roughness': 0.1, 'sheen_weight': 0.65,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'LEATHER': {
        'label': 'PBR_Leather', 'pattern': 'PEBBLE',
        'color': (0.24, 0.13, 0.08, 1.0), 'secondary': (0.13, 0.07, 0.04, 1.0),
        'metallic': 0.0, 'roughness': 0.44, 'bump_strength': 0.28,
        'ior': 1.5, 'specular': 0.44, 'transmission': 0.0,
        'coat_weight': 0.18, 'coat_roughness': 0.35, 'sheen_weight': 0.12,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'CAR_PAINT': {
        'label': 'PBR_CarPaint', 'pattern': 'FLAKE_COAT',
        'color': (0.58, 0.05, 0.06, 1.0), 'secondary': (0.88, 0.18, 0.16, 1.0),
        'metallic': 0.65, 'roughness': 0.18, 'bump_strength': 0.04,
        'ior': 1.52, 'specular': 0.6, 'transmission': 0.0,
        'coat_weight': 1.0, 'coat_roughness': 0.02, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 0.0,
    },
    'EMISSIVE_NEON': {
        'label': 'PBR_EmissiveNeon', 'pattern': 'NEON',
        'color': (0.12, 0.85, 1.0, 1.0), 'secondary': (0.05, 0.35, 0.65, 1.0),
        'metallic': 0.0, 'roughness': 0.20, 'bump_strength': 0.0,
        'ior': 1.45, 'specular': 0.5, 'transmission': 0.0,
        'coat_weight': 0.35, 'coat_roughness': 0.08, 'sheen_weight': 0.0,
        'anisotropic': 0.0, 'emission_strength': 12.0,
    },
}
from . import read_only as _read_only  # noqa: E402
PBR_PRESET_SPECS = _read_only.frozen(PBR_PRESET_SPECS)

_RGBA = nullable(array(number(0, 1), 4, 4))

ALL_PBR_PRESETS = PBR_PRESETS + tuple(MATSYNTH_PBR_PRESETS.keys())

MATERIAL_PBR_PRESET_SCHEMA = obj({
    'preset': enum(ALL_PBR_PRESETS),
    'name': nullable(text()),
    'color': _RGBA,
    'secondary_color': _RGBA,
    'roughness': nullable(number(0, 1)),
    'metallic': nullable(number(0, 1)),
    'scale': number(0.01, 1000, 1.0),
    'bump_strength': nullable(number(0, 1)),
    'wear': number(0, 1, 0.0),
    'burn': nullable(number(0, 1)),
    'wet': nullable(number(0, 1)),
    'seed': nullable(number(0, 10000)),
    'tint_strength': nullable(number(0, 1)),
    'face_mode': nullable(enum(SOLID_FACE_MODES)),
    'matter': nullable(enum(SOLID_MATTER_ENUM)),
    'earth_type': nullable(enum(EARTH_TYPE_ENUM)),
    'snow_preset': nullable(enum(SNOW_PRESET_ENUM)),
    'cloth_family': nullable(enum(CLOTH_FAMILY_ENUM)),
    'cloth_preset': nullable(integer(0, 27)),
    'emission_strength': nullable(number(0, 100)),
    'slot': integer(-1, 31, -1),
    'face_indices': dict(INDICES, minItems=0, default=[]),
    'also': ALSO,
    'shared': enum(['REFUSE', 'ALL_USERS'], 'REFUSE'),
}, ['preset'])

PBR_MUTATIONS = {'material_pbr_preset': ('object', 'mesh', 'materials', 'node_groups')}
PBR_CREATES = {'material_pbr_preset': ['material']}
PBR_NOTE = (
    "material_pbr_preset: builds a verified Blender 5.3 procedural PBR Principled BSDF material from 20 presets "
    "(metals, glass/water with use_raytrace_refraction set for EEVEE raytracing, plastics, rubber, ceramic, wood, "
    "stone, concrete, brick, fabric, leather, car paint, neon). Optional color/secondary_color (3-float RGB auto-promoted), "
    "roughness, metallic, scale, bump_strength (0 suppresses bump), wear (0..1), emission_strength, face_selector, also, shared."
)


def default_preset_name(preset):
    """Default datablock name when ``name`` is omitted on ``material_pbr_preset``."""
    if preset in MATSYNTH_PBR_PRESETS:
        return MATSYNTH_PBR_PRESETS[preset]['label']
    return PBR_PRESET_SPECS[preset]['label']


def resolved_preset_values(params):
    """Merge explicit user overrides onto preset defaults (pure Python, deterministic)."""
    if params['preset'] in MATSYNTH_PBR_PRESETS:
        ms = MATSYNTH_PBR_PRESETS[params['preset']]
        color = tuple(float(c) for c in params['color']) if params.get('color') is not None else ms['color']
        return {
            'preset': params['preset'], 'pattern': 'MICRO_NOISE', 'color': color,
            'secondary': tuple(c * 0.72 for c in color[:3]) + (color[3],),
            'metallic': float(params['metallic']) if params.get('metallic') is not None else ms['metallic'],
            'roughness': float(params['roughness']) if params.get('roughness') is not None else ms['roughness'],
            'scale': float(params.get('scale', 1.0)), 'bump_strength': 0.15, 'wear': float(params.get('wear', 0.0)),
            'emission_strength': float(params.get('emission_strength') or 0.0), 'ior': 1.5, 'specular': 0.5,
            'transmission': 0.0, 'coat_weight': float(ms.get('coat_weight', 0.0)), 'coat_roughness': 0.15,
            'sheen_weight': float(ms.get('sheen_weight', 0.0)), 'anisotropic': 0.0, 'transmissive': False,
        }
    spec = PBR_PRESET_SPECS[params['preset']]
    color = tuple(float(c) for c in params['color']) if params.get('color') is not None else spec['color']
    if params.get('secondary_color') is not None:
        secondary = tuple(float(c) for c in params['secondary_color'])
    elif params.get('color') is not None and params['preset'] != 'BRICK':
        # Derive harmonious darker/accent secondary tint when user overrides primary color only.
        factor = 1.25 if params['preset'] == 'CAR_PAINT' else 0.72
        secondary = (
            min(1.0, color[0] * factor),
            min(1.0, color[1] * factor),
            min(1.0, color[2] * factor),
            color[3],
        )
    else:
        secondary = spec['secondary']
    return {
        'preset': params['preset'],
        'pattern': spec['pattern'],
        'color': color,
        'secondary': secondary,
        'metallic': float(params['metallic']) if params.get('metallic') is not None else spec['metallic'],
        'roughness': float(params['roughness']) if params.get('roughness') is not None else spec['roughness'],
        'scale': float(params.get('scale', 1.0)),
        'bump_strength': float(params['bump_strength']) if params.get('bump_strength') is not None else spec['bump_strength'],
        'wear': float(params.get('wear', 0.0)),
        'emission_strength': (float(params['emission_strength']) if params.get('emission_strength') is not None
                              else spec['emission_strength']),
        'ior': spec['ior'],
        'specular': spec['specular'],
        'transmission': spec['transmission'],
        'coat_weight': spec['coat_weight'],
        'coat_roughness': spec['coat_roughness'],
        'sheen_weight': spec['sheen_weight'],
        'anisotropic': spec['anisotropic'],
        'transmissive': params['preset'] in TRANSMISSIVE_PRESETS,
    }


def pbr_bsdf_facts(params):
    """Principled BSDF facts matching ``action_pbr_ops.build_pbr_preset_graph`` for obligation replay."""
    if params['preset'] in MATSYNTH_PBR_PRESETS:
        return {'count': 1, 'name': 'Principled BSDF', 'linked': ['Base Color', 'Roughness'], 'shown': True}
    spec = PBR_PRESET_SPECS[params['preset']]
    pattern = spec['pattern']
    wear = float(params.get('wear', 0.0))
    linked = []
    if pattern not in ('CLEAN', 'NEON') or wear > 1e-6:
        linked.append('Base Color')
    if pattern not in ('CLEAN', 'NEON', 'RIPPLE') or wear > 1e-6:
        linked.append('Roughness')
    return {'count': 1, 'name': 'Principled BSDF', 'linked': sorted(linked), 'shown': True}


def canonical_material_pbr_preset(result, raw):
    """Cross-field validation for ``material_pbr_preset`` (including ``also`` guard)."""
    from .material_rules import canonical as material_canonical
    return material_canonical(result, raw)
