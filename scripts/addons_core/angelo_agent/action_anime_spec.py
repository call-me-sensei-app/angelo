# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed native anime & stylized 3D production action specs (pure Python, no bpy).

Defines the 6 deferred staged anime operations:
- ``anime_cel_shader``: 2/3-band cel/toon material builder (EEVEE_CEL, CYCLES_TOON, NPR_LIGHT)
- ``anime_outline``: inverted-hull Solidify + backface-culled ink outline
- ``anime_face_normals``: smooth ellipsoidal proxy normal transfer (live DATA_TRANSFER or baked)
- ``anime_lineart``: Blender 5.3 Grease Pencil v3 + LINEART ink pass
- ``anime_hair_strand``: tapered all-quad/curve stylized anime hair lock generator
- ``anime_lighting``: crisp 3-point anime lighting + color-management look setup
"""

from .action_schema_types import (
    ALIAS, ANGLES, NULLABLE_POINTER, SCALE, array, boolean, enum, integer, nullable, number, obj, text, vector,
)
from .action_world_spec import IMAGE_ID
from .anime_char_spec import (
    ANIME_CHAR_CREATE_KINDS,
    ANIME_CHAR_CREATES,
    ANIME_CHAR_GEOMETRY_KEEPS,
    ANIME_CHAR_MUTATIONS,
    ANIME_CHAR_NOTES,
    ANIME_CHAR_SCHEMAS,
    anime_char_read_only_target,
    anime_char_references,
    anime_char_resource_overrides,
    anime_char_spec_rules,
    anime_char_work_counts,
)
from .hair_sculpt_spec import (
    HAIR_CREATE_KINDS,
    HAIR_CREATES,
    HAIR_GEOMETRY_KEEPS,
    HAIR_MUTATIONS,
    HAIR_NOTES,
    HAIR_SCHEMAS,
    hair_references,
    hair_spec_rules,
    hair_work_counts,
    hair_written_extra,
)

RGBA = lambda default: array(number(0, 1), 4, 4, default)  # noqa: E731
RGB = lambda default: array(number(0, 1), 3, 3, default)  # noqa: E731

ANIME_STYLES = ('NPR_LIGHT', 'EEVEE_CEL', 'CYCLES_TOON', 'TOUMEIKAN')
NORMAL_MODES = ('DATA_TRANSFER', 'BONE_RADIAL')
LINEART_SOURCES = ('OBJECT', 'COLLECTION', 'SCENE')
HAIR_PROFILES = ('DIAMOND', 'CRESCENT', 'FLAT_RIBBON', 'OVAL')
VIEW_TRANSFORMS = ('Standard', 'AgX')

ANIME_CEL_SHADER_SCHEMA = obj({
    'material_name': text(64, default='AnimeCel'),
    'slot_index': nullable(integer(-1, 31)),
    'base_color': RGBA([0.95, 0.78, 0.72, 1.0]),
    'shadow_color': RGBA([0.58, 0.42, 0.52, 1.0]),
    'highlight_color': nullable(array(number(0, 1), 4, 4)),
    'bands': integer(2, 3, 2),
    'shadow_threshold': number(0, 1, 0.45),
    'shadow_softness': number(0, 0.5, 0.02),
    'highlight_threshold': number(0, 1, 0.85),
    'highlight_softness': number(0, 0.5, 0.03),
    'rim_color': nullable(array(number(0, 1), 4, 4)),
    'rim_strength': number(0, 5, 0.25),
    'rim_threshold': number(0, 1, 0.65),
    'rim_softness': number(0, 0.5, 0.05),
    'ridge_safe_rim': nullable(boolean(True)),
    'backlit_color': nullable(array(number(0, 1), 4, 4)),
    'backlit_strength': nullable(number(0, 2, 0.0)),
    'hair_specular': boolean(False),
    'base_texture': nullable(IMAGE_ID),
    'style': enum(ANIME_STYLES, 'NPR_LIGHT'),
})

ANIME_OUTLINE_SCHEMA = obj({
    'thickness': number(0.0001, 1.0, 0.008),
    'color': RGBA([0.03, 0.02, 0.04, 1.0]),
    'vertex_group': nullable(text(64)),
    'thickness_factor': number(0, 1, 0.2),
    'even_offset': nullable({'type': 'boolean'}),
    'thickness_clamp': number(0.0, 10.0, 1.0),
    'material_name': nullable(text(64)),
    'modifier_name': nullable(text(64)),
})

ANIME_FACE_NORMALS_SCHEMA = obj({
    'mode': enum(NORMAL_MODES, 'DATA_TRANSFER'),
    'vertex_group': nullable(text(64)),
    'center': nullable(vector()),
    'radii': nullable(array(number(0.0001, 1000), 3, 3)),
    'mix_factor': number(0, 1, 1.0),
    'apply': boolean(False),
    'armature': NULLABLE_POINTER,
    'bone_name': nullable(text(64)),
    'origin_offset': vector([0, 0, 0]),
    'store_smooth_rim': boolean(True),
    'modifier_name': nullable(text(64)),
})

ANIME_LINEART_SCHEMA = obj({
    'name': text(64, default='AnimeLineArt'),
    'alias': ALIAS,
    'source_type': enum(LINEART_SOURCES, 'OBJECT'),
    'collection': nullable(text(64)),
    'color': RGBA([0.02, 0.02, 0.03, 1.0]),
    'thickness': number(1, 100, 8),
    'crease_threshold': number(0, 180, 140),
    'use_contour': boolean(True),
    'use_crease': boolean(True),
    'use_material': boolean(True),
    'use_edge_mark': boolean(True),
})

ANIME_HAIR_STRAND_SCHEMA = obj({
    'name': text(64, default='AnimeHairStrand'),
    'alias': ALIAS,
    'profile': enum(HAIR_PROFILES, 'DIAMOND'),
    'length': number(0.01, 10.0, 0.5),
    'width': number(0.002, 2.0, 0.06),
    'thickness': number(0.001, 2.0, 0.025),
    'arch': number(-2.0, 2.0, 0.15),
    'taper_tip': number(0.0, 1.0, 0.05),
    'segments': integer(4, 32, 12),
    'location': vector([0, 0, 0]),
    'rotation': ANGLES,
    'scale': SCALE,
    'convert_to_mesh': boolean(True),
})

ANIME_LIGHTING_SCHEMA = obj({
    'key_angle_deg': number(0.1, 15.0, 1.0),
    'key_energy': number(0.1, 20.0, 3.5),
    'key_color': RGB([1.0, 0.97, 0.93]),
    'fill_color': RGB([0.72, 0.82, 1.0]),
    'fill_energy': number(0.0, 20.0, 0.8),
    'rim_color': RGB([1.0, 0.95, 0.88]),
    'rim_energy': number(0.0, 50.0, 2.5),
    'view_transform': nullable(enum(VIEW_TRANSFORMS)),
    'prefix': text(32, default='Anime'),
})

ANIME_SCHEMAS = {
    'anime_cel_shader': ANIME_CEL_SHADER_SCHEMA,
    'anime_outline': ANIME_OUTLINE_SCHEMA,
    'anime_face_normals': ANIME_FACE_NORMALS_SCHEMA,
    'anime_lineart': ANIME_LINEART_SCHEMA,
    'anime_hair_strand': ANIME_HAIR_STRAND_SCHEMA,
    'anime_lighting': ANIME_LIGHTING_SCHEMA,
    **ANIME_CHAR_SCHEMAS,
    **HAIR_SCHEMAS,
}

ANIME_CREATE_KINDS = frozenset({'anime_hair_strand'}) | ANIME_CHAR_CREATE_KINDS | HAIR_CREATE_KINDS
ANIME_SCENE_KINDS = frozenset({'anime_lighting'})
ANIME_SCENE_OR_OBJECT_KINDS = frozenset({'anime_lineart'})

ANIME_MUTATIONS = {
    'anime_cel_shader': ('object', 'mesh', 'materials', 'node_groups'),
    'anime_outline': ('object', 'mesh', 'materials', 'modifiers'),
    'anime_face_normals': ('object', 'mesh', 'modifiers', 'node_groups'),
    'anime_lineart': ('object',),
    'anime_hair_strand': ('object', 'mesh'),
    'anime_lighting': ('scene',),
    **ANIME_CHAR_MUTATIONS,
    **HAIR_MUTATIONS,
}

ANIME_CREATES = {
    'anime_cel_shader': ['material', 'node_group'],
    'anime_outline': ['material'],
    'anime_face_normals': ['object', 'mesh', 'node_group'],
    'anime_lineart': ['object', 'material'],
    'anime_hair_strand': ['object', 'mesh'],
    'anime_lighting': ['object', 'light'],
    **ANIME_CHAR_CREATES,
    **HAIR_CREATES,
}

ANIME_GEOMETRY_KEEPS = frozenset({
    'anime_cel_shader', 'anime_outline', 'anime_face_normals', 'anime_hair_strand',
}) | ANIME_CHAR_GEOMETRY_KEEPS | HAIR_GEOMETRY_KEEPS

ANIME_NOTES = {
    'anime_cel_shader': (
        "anime_cel_shader: builds a 2/3-band stylized anime material on a staged mesh. style: NPR_LIGHT "
        "(default; EEVEE Blender 5.3 AngeloNPRStylized node group with per-light LightEvaluation DIFFUSE/GLOSSY, "
        "LightInfo, ShadowRaycast, warm terminator scatter, ridge-safe rim, backlit translucency & LightAccumulation, "
        "plus Cycles Toon fallback), TOUMEIKAN (Translucent Anime Film look: soft shadow transition, cool shadow shift, "
        "smooth-normal ridge-safe rim, backlit glow, EEVEE+Cycles), EEVEE_CEL (legacy EEVEE-only ShaderToRGB->ColorRamp), "
        "or CYCLES_TOON (Toon BSDF). Optional rim, ridge_safe_rim, backlit_strength/color, hair_specular, base_texture."
    ),
    'anime_outline': (
        "anime_outline: adds a real-time inverted-hull ink outline (backface-culled shadowless Emission slot "
        "compatible with both EEVEE and Cycles + flipped-normal Solidify modifier); auto-disables even_offset "
        "on stylized hair walls and defaults thickness_clamp=1.0 to prevent sharp-tip spikes."
    ),
    'anime_face_normals': (
        "anime_face_normals: transfers smooth ellipsoidal normals onto a face or hair mesh to eliminate harsh "
        "polygon shadow triangles. mode='DATA_TRANSFER' (default) uses a hidden ellipsoid proxy (apply=true bakes "
        "custom normals); mode='BONE_RADIAL' installs deformation-immune Angelo_BoneRadialNormals_GN driven by the "
        "posed Head bone (zero hair-physics noise, also stores angelo_smooth_normal for ridge-safe rim lighting)."
    ),
    'anime_lineart': (
        "anime_lineart: creates a Blender 5.3 Grease Pencil v3 object with a LINEART ink modifier (source_type OBJECT "
        "targets a staged mesh; COLLECTION/SCENE targets the scene handle). thickness 1..100 maps to GPv3 stroke radius."
    ),
    'anime_hair_strand': (
        "anime_hair_strand: generates a tapered stylized anime hair lock (DIAMOND, CRESCENT, FLAT_RIBBON, OVAL) "
        "as an all-quad UV-mapped mesh with exact cross-section (convert_to_mesh=true) or editable beveled 3D curve "
        "honoring width/thickness/facets (convert_to_mesh=false)."
    ),
    'anime_lighting': (
        "anime_lighting: targets the scene handle (auto-bound when omitted) to create a crisp 3-point anime light rig "
        "(hard-edge key SUN, shadowless cool fill, rim kick) and optionally set view_settings.view_transform "
        "(Standard or AgX; null leaves scene color management unchanged)."
    ),
    **ANIME_CHAR_NOTES,
    **HAIR_NOTES,
}

ANIME_CAPABILITIES = (
    'Stylized 3D: anime_* (character/eyes/hair/sdf/garment/check + cel/outline/normals/lineart/lighting), '
    'stylized_hair_* (panel/wall/braid/highlight/spec/texture)'
)


def canonical_anime_cel_shader(result, _raw):
    params = result['parameters']
    if params['bands'] == 3 and params['highlight_threshold'] <= params['shadow_threshold']:
        raise ValueError('anime_cel_shader highlight_threshold must be strictly greater than shadow_threshold for 3 bands')


def canonical_anime_lineart(result, _raw):
    params = result['parameters']
    if params['collection'] is not None and params['source_type'] != 'COLLECTION':
        raise ValueError('anime_lineart collection requires source_type COLLECTION')


def anime_spec_rules():
    return {
        'anime_cel_shader': canonical_anime_cel_shader,
        'anime_lineart': canonical_anime_lineart,
        **anime_char_spec_rules(),
        **hair_spec_rules(),
    }


def anime_references(operation):
    kind, params = operation['kind'], operation['parameters']
    extra = [params['armature']] if (kind == 'anime_face_normals' and params.get('armature') is not None) else []
    return extra + anime_char_references(kind, params) + hair_references(kind, params)


def anime_written_extra(operation):
    kind, params = operation['kind'], operation['parameters']
    return hair_written_extra(kind, params)


def anime_read_only_target(operation):
    return anime_char_read_only_target(operation['kind'], operation['parameters'])


def anime_hair_counts(params):
    """Mesh or evaluated-curve vertex/edge/face estimate for anime_hair_strand."""
    ring_verts = {'DIAMOND': 4, 'FLAT_RIBBON': 4, 'CRESCENT': 6, 'OVAL': 8}[params['profile']]
    cap_quads = {'DIAMOND': 1, 'FLAT_RIBBON': 1, 'CRESCENT': 2, 'OVAL': 3}[params['profile']]
    segs = params['segments']
    if not params['convert_to_mesh']:
        bevel_res = 0 if params['profile'] in ('DIAMOND', 'FLAT_RIBBON') else 2
        bevel_ring = 4 * (bevel_res + 1) + (2 if params['width'] > params['thickness'] else 0)
        eval_segs = segs * 12
        verts = (eval_segs + 1) * bevel_ring
        faces = eval_segs * bevel_ring + 2
        edges = 2 * faces
        return verts, edges, faces
    verts = ring_verts * (segs + 1)
    faces = ring_verts * segs + 2 * cap_quads
    edges = ring_verts * (2 * segs + 1) + 2 * max(0, cap_quads - 1)
    return verts, edges, faces


_ANIME_CHAR_KINDS = frozenset(ANIME_CHAR_SCHEMAS)
_HAIR_KINDS = frozenset(HAIR_SCHEMAS)


def anime_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind == 'anime_hair_strand':
        return anime_hair_counts(params)
    if kind == 'anime_face_normals' and not params['apply']:
        return v + 386, e + 768, f + 384
    if kind in _ANIME_CHAR_KINDS:
        return anime_char_work_counts(kind, params, base_counts)
    if kind in _HAIR_KINDS:
        return hair_work_counts(kind, params, base_counts)
    return v, e, f


def anime_resource_overrides(kind, params):
    """Return ``(mutates, properties)`` overrides for anime ops when context-dependent."""
    if kind == 'anime_lighting':
        props = ['view_settings.view_transform', 'view_settings.look'] if params['view_transform'] is not None else []
        return ['scene'], props
    if kind == 'anime_lineart':
        if params['source_type'] in ('SCENE', 'COLLECTION'):
            return ['scene'], []
        return ['object'], []
    if kind == 'anime_hair_strand':
        return (['object', 'mesh'] if params['convert_to_mesh'] else ['object', 'curve']), []
    return anime_char_resource_overrides(kind, params)
