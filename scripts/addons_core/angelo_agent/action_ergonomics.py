# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Forgiving pre-validation canonicalization and CAD pattern/pipe specs (no bpy).

Normalizes bare string selector shortcuts (e.g. ``"top"``, ``"z>0.5"``,
``"top_rim"``, ``"sharp:45"``) and unambiguous parameter aliases (``r->radius``,
``h->height|depth``, ``w->width``, ``segs->segments``, ``pos->location``,
``rot->rotation``, ``t->thickness``) BEFORE strict closed-schema validation
with ZERO schema token bloat. Never swallows genuinely unknown or conflicting
keys.
"""

import math
import re

from .action_schema_types import boolean, enum, integer, nullable, number, obj, tagged_member, vector
from .action_selectors import AXES, EDGE_PRESETS, FACE_PRESETS
from .anime_char_spec import ANIME_CHAR_ERGONOMIC_ENUMS, ANIME_CHAR_RGBA_FIELDS
from .hair_sculpt_spec import HAIR_ERGONOMIC_ENUMS, HAIR_RGBA_FIELDS
from .studios.parametric_character.catalog_aliases import PARAM_CHAR_ERGONOMIC_ENUMS, PARAM_CHAR_RGBA_FIELDS

_FACE_PRESET_SET = frozenset(FACE_PRESETS)
_EDGE_PRESET_SET = frozenset(EDGE_PRESETS)
_BOUNDARY_SET = frozenset(('ANY', 'ONLY', 'EXCLUDE'))

_FLOAT_RE = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
_COORD_CMP_RE = re.compile(r'^\s*([xyzXYZ])\s*(>=|<=|>|<|==|=)\s*(' + _FLOAT_RE + r')\s*$')
_COORD_SLAB_RE = re.compile(r'^\s*(' + _FLOAT_RE + r')\s*(<=|<)\s*([xyzXYZ])\s*(<=|<)\s*(' + _FLOAT_RE + r')\s*$')
_SHARP_DEG_RE = re.compile(r'^\s*sharp\s*:\s*(' + _FLOAT_RE + r')\s*$', re.IGNORECASE)

# Short parameter aliases -> ordered candidate canonical field names.
# Applied ONLY when the alias is not itself a schema property, the canonical
# field exists in the active schema variant, and the canonical field is absent.
PARAM_ALIASES = {
    'r': ('radius',),
    'h': ('height', 'depth'),
    'w': ('width',),
    'segs': ('segments',),
    'pos': ('location',),
    'rot': ('rotation',),
    't': ('thickness',),
    'cel_color': ('base_color',),
    'color': ('base_color',),
    'ink_color': ('color',),
    'outline_color': ('color',),
    'name': ('material_name',),
}

# Ergonomic case-insensitive enum fields added in v2.3.0 Wave 2 / 2.5 (never widens
# pre-existing strict Blender enums like modifier type 'skin').
_ERGONOMIC_ENUMS = {
    'object_align': {
        'mode': frozenset(('ON', 'MIN', 'CENTER', 'MAX')),
        'axis': frozenset(AXES),
        'reference_edge': frozenset(('MIN', 'CENTER', 'MAX')),
        'align_x': frozenset(('KEEP', 'CENTER', 'MIN', 'MAX')),
        'align_y': frozenset(('KEEP', 'CENTER', 'MIN', 'MAX')),
    },
    'mesh_boolean': {
        'operation': frozenset(('DIFFERENCE', 'UNION', 'INTERSECT')),
        'solver': frozenset(('MANIFOLD', 'EXACT', 'FLOAT')),
    },
    'pattern_radial': {
        'axis': frozenset(AXES),
    },
    'anime_cel_shader': {
        'style': frozenset(('EEVEE_CEL', 'CYCLES_TOON', 'NPR_LIGHT', 'TOUMEIKAN')),
    },
    'anime_face_normals': {
        'mode': frozenset(('DATA_TRANSFER', 'BONE_RADIAL')),
    },
    'anime_lineart': {
        'source_type': frozenset(('OBJECT', 'COLLECTION', 'SCENE')),
    },
    'anime_hair_strand': {
        'profile': frozenset(('DIAMOND', 'CRESCENT', 'FLAT_RIBBON', 'OVAL')),
    },
    'create_lathe': {
        'axis': frozenset(AXES),
    },
    'create_sweep': {
        'interpolation': frozenset(('LINEAR', 'CATMULL_ROM')),
        'profile_preset': frozenset(('CIRCLE', 'RECT', 'RING', 'ARCH', 'CHAMFER_RECT', 'I_BEAM', 'L_ANGLE')),
    },
    'mesh_cleanup': {
        'symmetrize': frozenset((
            'NEG_X_TO_POS_X', 'POS_X_TO_NEG_X',
            'NEG_Y_TO_POS_Y', 'POS_Y_TO_NEG_Y',
            'NEG_Z_TO_POS_Z', 'POS_Z_TO_NEG_Z',
        )),
        'shade_mode': frozenset(('KEEP', 'SMOOTH', 'FLAT', 'AUTO_SMOOTH')),
    },
    'mesh_bridge_fill': {
        'operation': frozenset(('BRIDGE_LOOPS', 'GRID_FILL', 'CAP_HOLES', 'SOLIDIFY_SHELL', 'POKE')),
    },
    'material_pbr_preset': {
        'preset': frozenset((
            'STEEL_BRUSHED', 'CHROME', 'GOLD', 'COPPER', 'CAST_IRON', 'GLASS_CLEAR', 'GLASS_FROSTED', 'WATER',
            'PLASTIC_GLOSSY', 'PLASTIC_MATTE', 'RUBBER', 'CERAMIC', 'WOOD', 'STONE', 'CONCRETE', 'BRICK',
            'FABRIC', 'LEATHER', 'CAR_PAINT', 'EMISSIVE_NEON',
        )),
        'shared': frozenset(('REFUSE', 'ALL_USERS')),
    },
    'scene_studio_setup': {
        'preset': frozenset(('PRODUCT_STUDIO', 'DRAMATIC_RIM', 'SOFT_DAYLIGHT', 'DARK_SHOWCASE', 'CAMERA_ONLY', 'JEWELRY_MACRO')),
        'backdrop': frozenset(('NONE', 'CYCLORAMA', 'FLOOR_ONLY')),
        'color_management': frozenset(('KEEP', 'AGX_DEFAULT', 'AGX_PUNCHY', 'AGX_HIGH_CONTRAST')),
    },
    'object_place_on_surface': {
        'contact_mode': frozenset(('CENTER', 'MIN_FOOTPRINT', 'MAX_FOOTPRINT', 'AVERAGE')),
        'up_axis': frozenset(('Z', 'Y', 'X', '-Z', '-Y', '-X')),
    },
    'object_arrange': {
        'mode': frozenset(('MIRROR_GEOMETRY', 'RING', 'ARC', 'STACK')),
        'axis': frozenset(AXES),
        'orient': frozenset(('TANGENT', 'INWARD', 'OUTWARD', 'KEEP')),
        'align': frozenset(('CENTER', 'MIN', 'MAX')),
    },
    **ANIME_CHAR_ERGONOMIC_ENUMS,
    **HAIR_ERGONOMIC_ENUMS,
    **PARAM_CHAR_ERGONOMIC_ENUMS,
}

_ANIME_RGBA_FIELDS = {
    'anime_cel_shader': ('base_color', 'shadow_color', 'highlight_color', 'rim_color', 'backlit_color'),
    'anime_outline': ('color',),
    'anime_lineart': ('color',),
    'material_pbr_preset': ('color', 'secondary_color'),
    'scene_studio_setup': ('backdrop_color',),
    **ANIME_CHAR_RGBA_FIELDS,
    **HAIR_RGBA_FIELDS,
    **PARAM_CHAR_RGBA_FIELDS,
}
_ANIME_RGB_FIELDS = ('key_color', 'fill_color', 'rim_color')
_VIEW_TRANSFORM_MAP = {'standard': 'Standard', 'agx': 'AgX'}

PIPE_FIELDS = {
    'outer_radius': number(0.000001, 1000, 1),
    'inner_radius': number(0.000001, 1000, 0.5),
    'depth': number(0.000001, 1000, 2),
    'segments': integer(3, 128, 32),
}

PATTERN_LINEAR_SCHEMA = obj({
    'count': integer(2, 64),
    'offset': vector(limit=10000),
}, ['count', 'offset'])

PATTERN_RADIAL_SCHEMA = obj({
    'count': integer(2, 64),
    'axis': enum(AXES, 'Z'),
    'center': vector([0, 0, 0]),
    'radius': nullable(number(0, 10000)),
    'angle': number(-2 * math.pi - 1e-3, 2 * math.pi + 1e-3, 2 * math.pi),
    'rotate_items': boolean(True),
}, ['count'])


_HEX_RGBA_RE = re.compile(r'^#([0-9a-fA-F]{6}|[0-9a-fA-F]{8})$')


def _parse_hex_rgba(value):
    if type(value) is not str:
        return None
    m = _HEX_RGBA_RE.match(value.strip())
    if not m:
        return None
    h = m.group(1)
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    a = int(h[6:8], 16) / 255.0 if len(h) == 8 else 1.0
    return [r, g, b, a]


def _coerce_rgba(val):
    if type(val) is list and len(val) == 3 and all(type(c) in (int, float) for c in val):
        return val + [1.0]
    return _parse_hex_rgba(val) if type(val) is str else None


def canonical_create_primitive(result, _raw):
    params = result['parameters']
    if params['primitive'] == 'PIPE' and params['inner_radius'] >= params['outer_radius']:
        raise ValueError('PIPE inner_radius must be strictly less than outer_radius')


def canonical_pattern_linear(result, _raw):
    offset = result['parameters']['offset']
    if math.sqrt(sum(v * v for v in offset)) < 1e-6:
        raise ValueError('pattern_linear offset must be nonzero')


def canonical_pattern_radial(result, _raw):
    angle = result['parameters']['angle']
    if abs(angle) < 1e-6:
        raise ValueError('pattern_radial angle must be nonzero')
    if abs(angle) > 2.0 * math.pi:
        result['parameters']['angle'] = math.copysign(2.0 * math.pi, angle)


def _parse_finite(text, label):
    try:
        value = float(text)
    except (ValueError, OverflowError) as error:
        raise ValueError(f'{label} requires a finite number') from error
    if not math.isfinite(value):
        raise ValueError(f'{label} requires a finite number')
    return value


def canonicalize_face_selector(value):
    """Canonicalize a bare string shortcut or forgiving face_selector dict."""
    if value is None:
        return None
    if type(value) is str:
        raw = value.strip()
        if not raw:
            raise ValueError('face_selector shortcut cannot be blank')
        upper = raw.upper()
        if upper in _FACE_PRESET_SET:
            return {'preset': upper}
        match = _COORD_CMP_RE.match(raw)
        if match:
            axis, op, num_str = match.groups()
            num = _parse_finite(num_str, 'face_selector coordinate')
            axis_up = axis.upper()
            if op == '>':
                return {'coord_axis': axis_up, 'coord_min': num, 'coord_min_exclusive': True}
            if op == '>=':
                return {'coord_axis': axis_up, 'coord_min': num}
            if op == '<':
                return {'coord_axis': axis_up, 'coord_max': num, 'coord_max_exclusive': True}
            if op == '<=':
                return {'coord_axis': axis_up, 'coord_max': num}
            return {'coord_axis': axis_up, 'coord_min': num, 'coord_max': num}
        slab = _COORD_SLAB_RE.match(raw)
        if slab:
            lo_str, op1, axis, op2, hi_str = slab.groups()
            out = {
                'coord_axis': axis.upper(),
                'coord_min': _parse_finite(lo_str, 'face_selector coord_min'),
                'coord_max': _parse_finite(hi_str, 'face_selector coord_max'),
            }
            if op1 == '<':
                out['coord_min_exclusive'] = True
            if op2 == '<':
                out['coord_max_exclusive'] = True
            return out
        raise ValueError(
            "Unsupported face_selector shortcut %r; use a preset (top, bottom, front, back, left, right, sides, "
            "max_z, min_z, max_x, min_x, max_y, min_y) or a coordinate range like 'z>0.5'" % raw[:64]
        )
    if type(value) is dict:
        out = dict(value)
        preset = out.get('preset')
        if type(preset) is str and preset.strip().upper() in _FACE_PRESET_SET:
            out['preset'] = preset.strip().upper()
        c_axis = out.get('coord_axis')
        if type(c_axis) is str and c_axis.strip().upper() in AXES:
            out['coord_axis'] = c_axis.strip().upper()
        return out
    return value


def canonicalize_edge_selector(value):
    """Canonicalize a bare string shortcut or forgiving edge_selector dict."""
    if value is None:
        return None
    if type(value) is str:
        raw = value.strip()
        if not raw:
            raise ValueError('edge_selector shortcut cannot be blank')
        upper = raw.upper()
        if upper in _EDGE_PRESET_SET:
            return {'preset': upper}
        lower = raw.lower()
        if lower == 'sharp':
            return {'angle_min': math.radians(30.0)}
        if lower == 'marked_sharp':
            return {'sharp': True}
        if lower == 'boundary':
            return {'boundary': 'ONLY'}
        sharp_match = _SHARP_DEG_RE.match(raw)
        if sharp_match:
            deg = _parse_finite(sharp_match.group(1), 'edge_selector sharp angle')
            if not 0.0 <= deg <= 180.0:
                raise ValueError('edge_selector sharp:<degrees> requires an angle from 0 to 180')
            return {'angle_min': math.radians(deg)}
        raise ValueError(
            "Unsupported edge_selector shortcut %r; use vertical, horizontal, top_rim, bottom_rim, outer_rim, "
            "sharp, marked_sharp, sharp:<degrees> or boundary" % raw[:64]
        )
    if type(value) is dict:
        out = dict(value)
        preset = out.get('preset')
        if type(preset) is str and preset.strip().upper() in _EDGE_PRESET_SET:
            out['preset'] = preset.strip().upper()
        boundary = out.get('boundary')
        if type(boundary) is str and boundary.strip().upper() in _BOUNDARY_SET:
            out['boundary'] = boundary.strip().upper()
        pair = out.get('between_faces')
        if type(pair) is list:
            out['between_faces'] = [canonicalize_face_selector(item) for item in pair]
        return out
    return value


def normalize_aliases(mapping, allowed_properties):
    """Rename unambiguous short aliases into absent canonical schema keys.

    Raises ValueError on conflicting alias + canonical pairs. Leaves genuinely
    unknown keys untouched so strict validation rejects them clearly.
    """
    if type(mapping) is not dict or not isinstance(allowed_properties, dict):
        return mapping
    changed = False
    result = {}
    for key, val in mapping.items():
        if key in allowed_properties:
            result[key] = val
            continue
        candidates = PARAM_ALIASES.get(key)
        if candidates:
            target = next((cand for cand in candidates if cand in allowed_properties), None)
            if target is not None:
                if target in mapping or target in result:
                    raise ValueError(f'Conflicting parameter alias {key!r} and canonical field {target!r}')
                result[target] = val
                changed = True
                continue
        result[key] = val
    return result if changed else mapping


def _active_object_schema(schema, value):
    """Resolve a oneOf parameter schema to its single tagged variant when applicable."""
    if not isinstance(schema, dict):
        return None
    if 'oneOf' in schema:
        return tagged_member(value, schema['oneOf'])
    return schema if schema.get('type') == 'object' else None


def canonicalize_operation(operation, operation_schema):
    """Apply safe, deterministic ergonomic canonicalization before strict validation."""
    if type(operation) is not dict or type(operation.get('parameters')) is not dict:
        return operation
    params = operation['parameters']
    kind = operation.get('kind')
    params_schema = operation_schema.get('properties', {}).get('parameters') if isinstance(operation_schema, dict) else None
    active = _active_object_schema(params_schema, params)
    props = active.get('properties') if isinstance(active, dict) and active.get('additionalProperties') is False else None

    updated = normalize_aliases(params, props) if props else params
    if updated is params:
        updated = dict(params)
        copied = False
    else:
        copied = True

    if props and 'settings' in updated and type(updated['settings']) is dict:
        settings_schema = props.get('settings')
        if (isinstance(settings_schema, dict) and settings_schema.get('type') == 'object'
                and settings_schema.get('additionalProperties') is False):
            norm_settings = normalize_aliases(updated['settings'], settings_schema.get('properties'))
            if norm_settings is not updated['settings']:
                updated['settings'] = norm_settings
                copied = True

    if 'face_selector' in updated:
        norm_face = canonicalize_face_selector(updated['face_selector'])
        if norm_face != updated['face_selector']:
            updated['face_selector'] = norm_face
            copied = True
    if 'edge_selector' in updated:
        norm_edge = canonicalize_edge_selector(updated['edge_selector'])
        if norm_edge != updated['edge_selector']:
            updated['edge_selector'] = norm_edge
            copied = True

    ergonomic_fields = _ERGONOMIC_ENUMS.get(kind)
    if ergonomic_fields:
        for field, allowed_vals in ergonomic_fields.items():
            val = updated.get(field)
            if type(val) is str:
                up = val.strip().upper()
                if up in allowed_vals and up != val:
                    updated[field] = up
                    copied = True

    if kind == 'anime_lighting':
        vt = updated.get('view_transform')
        if type(vt) is str:
            mapped = _VIEW_TRANSFORM_MAP.get(vt.strip().lower())
            if mapped is not None and mapped != vt:
                updated['view_transform'] = mapped
                copied = True
        for field in _ANIME_RGB_FIELDS:
            val = updated.get(field)
            if type(val) is list and len(val) == 4 and all(type(c) in (int, float) for c in val):
                updated[field] = val[:3]
                copied = True

    rgba_fields = _ANIME_RGBA_FIELDS.get(kind)
    if rgba_fields:
        for field in rgba_fields:
            coerced = _coerce_rgba(updated.get(field))
            if coerced is not None:
                updated[field] = coerced
                copied = True

    if kind in ('garment_pattern_create', 'garment_procedural_shell') and type(updated.get('tier_colors')) is list:
        tc_out, tc_chg = [], False
        for item in updated['tier_colors']:
            c_it = _coerce_rgba(item)
            tc_out.append(c_it if c_it is not None else item)
            tc_chg = tc_chg or (c_it is not None)
        if tc_chg:
            updated['tier_colors'], copied = tc_out, True

    if kind == 'anime_eye_kit' and type(updated.get('face_curves_mm')) is list:
        fc_out, fc_chg = [], False
        for item in updated['face_curves_mm']:
            if type(item) is dict:
                ni, ic = dict(item), False
                c_it = _coerce_rgba(ni.get('color'))
                if c_it is not None: ni['color'], ic = c_it, True
                if type(ni.get('role')) is str and ni['role'].strip().upper() != ni['role']:
                    ni['role'], ic = ni['role'].strip().upper(), True
                fc_out.append(ni if ic else item)
                fc_chg = fc_chg or ic
            else:
                fc_out.append(item)
        if fc_chg:
            updated['face_curves_mm'], copied = fc_out, True

    if kind == 'shader_nodes' and type(updated.get('nodes')) is list:
        norm_nodes, nodes_changed = _canonicalize_color_ramp_nodes(updated['nodes'])
        if nodes_changed:
            updated['nodes'] = norm_nodes
            copied = True

    if not copied:
        return operation
    result = dict(operation)
    result['parameters'] = updated
    return result


def _canonicalize_color_ramp_nodes(nodes):
    changed = False
    out = []
    for node in nodes:
        if type(node) is dict and node.get('type') == 'VAL_TO_RGB' and type(node.get('settings')) is dict:
            stops = node['settings'].get('stops')
            if type(stops) is list:
                new_stops, stop_changed = [], False
                for entry in stops:
                    if type(entry) is dict:
                        keys = set(entry)
                        if keys not in ({'color', 'position'}, {'color', 'pos'}):
                            raise ValueError(
                                "ColorRamp stop object must specify exact keys 'color' and one of 'position' or 'pos'"
                            )
                        pos = entry['position'] if 'position' in entry else entry['pos']
                        col = entry['color']
                        if type(col) is list and len(col) == 3 and all(type(c) in (int, float) for c in col):
                            col = col + [1.0]
                        new_stops.append([pos, col])
                        stop_changed = True
                    elif (type(entry) is list and len(entry) == 2 and type(entry[1]) is list
                          and len(entry[1]) == 3 and all(type(c) in (int, float) for c in entry[1])):
                        new_stops.append([entry[0], entry[1] + [1.0]])
                        stop_changed = True
                    else:
                        new_stops.append(entry)
                if stop_changed:
                    new_node = dict(node, settings=dict(node['settings'], stops=new_stops))
                    out.append(new_node)
                    changed = True
                    continue
        out.append(node)
    return (out if changed else nodes), changed


def canonicalize_recipe_parameters(parameters, recipe_schema):
    """Apply forgiving alias canonicalization to recipe parameters before strict validation."""
    if type(parameters) is not dict or not isinstance(recipe_schema, dict):
        return parameters
    if recipe_schema.get('additionalProperties') is not False:
        return parameters
    return normalize_aliases(parameters, recipe_schema.get('properties'))
