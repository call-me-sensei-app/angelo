# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed native Stylized Hair Toolkit specs, presets, and validation rules (pure Python, no bpy, no numpy).

Defines the deferred staged stylized-hair scene-program operations:
- ``stylized_hair_panel``: 3D floating Drawing Panel guide ribbon/shell anchored to a head or standalone
- ``stylized_hair_wall``: curve-to-wall quad loft (F) + optional tapered volume extrusion (E) + optional Pose Lock LBS unpose
- ``stylized_hair_braid``: modular all-quad link-based braid array swept along a guide curve
- ``stylized_hair_highlight``: EEVEE Next & Cycles stylized anime hair angel-ring highlight shader
- ``stylized_hair_spec``: build an editable assembly from declarative layer and lock JSON
- ``stylized_hair_texture``: strand-local fills, gradients, brushes, masks and layer anchors
"""

from . import read_only
from .hair_texture_spec import TEXTURE_SCHEMA, validate_edit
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

RGBA = lambda default: array(number(0, 1), 4, 4, default)  # noqa: E731
NULLABLE_RGBA = nullable(array(number(0, 1), 4, 4))

HAIR_PROFILES = ('DIAMOND', 'CRESCENT', 'FLAT_RIBBON', 'OVAL')
CUSTOM_PROFILE_PRESETS = (
    'DIAMOND', 'CRESCENT', 'FLAT_RIBBON', 'OVAL',
    'TRIANGLE', 'TRAPEZOID', 'HALF_CIRCLE', 'STAR', 'WING',
)
PANEL_PRESETS = ('FRONT_BANGS', 'SIDE_LOCKS', 'BACK_SHELL', 'CROWN_CAP', 'LAYER_SHELL', 'FREE_RIBBON')
PANEL_SIDES = ('BOTH', 'LEFT', 'RIGHT')
HIGHLIGHT_PRESET_NAMES = ('SOFT_RING', 'CRISP_COMB', 'DOUBLE_HALO', 'SILKY_GLOW')
PROJECTION_MODES = ('UV', 'HEAD_DOME')
HAIR_CONSTRUCTION_METHODS = ('HYBRID_SHEETS', 'SCULPTED_SHEETS', 'LAYERED_CLUMPS')

HAIR_CONSTRUCTION_METHOD_PRESETS = read_only.frozen({
    'HYBRID_SHEETS': {
        'label': 'Hybrid Relief Sheets + Hero Clumps',
        'summary': (
            'Continuous relief-sculpted crown/parting/nape sheets (zero crown zippers) combined with '
            'rounded nu=5 hero clumps for bangs, ear framing, side waves, and wide crossing ribbons.'
        ),
        'recommended_for': 'Best out-of-the-box Genshin/HSR 3D fidelity without hand-painting.',
        'paint_over_ready': False,
        'default_cross_sections': 5,
        'default_strand_relief_mm': 1.8,
        'default_inner_edge_ratio': 0.30,
        'default_render_turntable_8view': True,
    },
    'SCULPTED_SHEETS': {
        'label': 'Smooth Sculpted Sheets (Paint-Over Shell)',
        'summary': (
            'HoYoverse-style continuous closed multi-tip sculpted hair sheets with clean low-seam UVs '
            'and minimal hero accent locks.'
        ),
        'recommended_for': 'Artists who want to hand-paint/texture-paint hair strands over a smooth shell, or ultra-low mobile budgets.',
        'paint_over_ready': True,
        'default_cross_sections': 5,
        'default_strand_relief_mm': 0.0,
        'default_inner_edge_ratio': 0.25,
        'default_render_turntable_8view': True,
    },
    'LAYERED_CLUMPS': {
        'label': 'Layered 3D Clumps',
        'summary': (
            '100% individual Big/Medium/Small nu=5 volumetric hair clumps layered inner-to-outer with zero continuous sheets.'
        ),
        'recommended_for': 'Maximum sculpted 3D silhouette depth, per-lock rigging/physics, and textureless cel/clay renders.',
        'paint_over_ready': False,
        'default_cross_sections': 5,
        'default_strand_relief_mm': 0.0,
        'default_inner_edge_ratio': 0.32,
        'default_render_turntable_8view': True,
    },
})


def construction_method_preset(method):
    """Return a fresh copy of the construction-method preset dict for ``method``."""
    key = str(method or 'HYBRID_SHEETS').upper()
    return dict(HAIR_CONSTRUCTION_METHOD_PRESETS.get(key, HAIR_CONSTRUCTION_METHOD_PRESETS['HYBRID_SHEETS']))

PANEL_TAG = 'angelo_hair_panel'
PANEL_META_PROP = 'angelo_hair_panel_meta'
GUIDE_TAG = 'angelo_hair_guide'
PARTING_TAG = 'angelo_hair_parting'
WALL_TAG = 'angelo_hair_wall'
WALL_META_PROP = 'angelo_hair_wall_meta'
LIVE_META_PROP = 'angelo_hair_live'
LAYER_TAG = 'angelo_hair_layer'
SCALP_REF_PROP = 'angelo_hair_scalp_ref'
POSE_LOCK_PROP = 'angelo_hair_pose_lock'
POSE_BAKED_PROP = 'angelo_hair_pose_baked'

HAIR_COLOR_PALETTE = read_only.frozen({
    'MIDNIGHT': (0.14, 0.20, 0.48, 1.0),
    'INK': (0.07, 0.08, 0.13, 1.0),
    'CHESTNUT': (0.34, 0.18, 0.12, 1.0),
    'BLONDE': (0.86, 0.72, 0.34, 1.0),
    'ROSE': (0.82, 0.36, 0.52, 1.0),
    'SILVER': (0.76, 0.80, 0.88, 1.0),
})

MAX_CURVES_PER_WALL = 16
MAX_POINTS_PER_CURVE = 64
MAX_BRAID_LINKS = 64

HIGHLIGHT_PRESETS = read_only.frozen({
    'SOFT_RING': {
        'highlight_strength': 0.75, 'band_height': 0.27, 'band_width': 0.14,
        'comb_breakup': 0.22, 'comb_frequency': 10.0, 'view_tilt': 0.18, 'secondary_strength': 0.15,
    },
    'CRISP_COMB': {
        'highlight_strength': 0.95, 'band_height': 0.28, 'band_width': 0.11,
        'comb_breakup': 0.55, 'comb_frequency': 16.0, 'view_tilt': 0.25, 'secondary_strength': 0.22,
    },
    'DOUBLE_HALO': {
        'highlight_strength': 0.90, 'band_height': 0.24, 'band_width': 0.09,
        'comb_breakup': 0.35, 'comb_frequency': 14.0, 'view_tilt': 0.20, 'secondary_strength': 0.65,
    },
    'SILKY_GLOW': {
        'highlight_strength': 0.65, 'band_height': 0.32, 'band_width': 0.20,
        'comb_breakup': 0.12, 'comb_frequency': 8.0, 'view_tilt': 0.32, 'secondary_strength': 0.30,
    },
})


def highlight_preset_params(preset):
    """Return a fresh copy of the shader parameter defaults for ``preset``."""
    return dict(HIGHLIGHT_PRESETS.get(preset, HIGHLIGHT_PRESETS['CRISP_COMB']))


STYLIZED_HAIR_PANEL_SCHEMA = obj({
    'preset': enum(PANEL_PRESETS, 'FRONT_BANGS'),
    'head_object': NULLABLE_POINTER,
    'side': enum(PANEL_SIDES, 'BOTH'),
    'clearance_mm': number(0.5, 80.0, 6.0),
    'width': number(0.02, 2.0, 0.22),
    'length': number(0.02, 2.5, 0.26),
    'arch': number(-1.0, 1.5, 0.22),
    'segments_u': integer(2, 32, 8),
    'segments_v': integer(2, 32, 10),
    'name': text(64, default='StylizedHairPanel'),
    'alias': ALIAS,
    'location': vector([0, 0, 0]),
    'rotation': ANGLES,
    'scale': SCALE,
})

STYLIZED_HAIR_WALL_SCHEMA = obj({
    'curves': array(POINTER, 0, MAX_CURVES_PER_WALL, []),
    'guide_points': array(array(vector(), 2, MAX_POINTS_PER_CURVE), 0, MAX_CURVES_PER_WALL, []),
    'scalp_object': NULLABLE_POINTER,
    'collision_objects': array(POINTER, 0, 16, []),
    'armature': NULLABLE_POINTER,
    'unpose_to_rest': boolean(False),
    'samples_v': integer(4, 64, 14),
    'cyclic_u': boolean(False),
    'auto_order': boolean(True),
    'weld_radius': number(0.0, 0.25, 0.015),
    'clearance_mm': number(0.0, 25.0, 2.5),
    'extrude_thickness': number(0.0, 0.5, 0.018),
    'profile': enum(HAIR_PROFILES, 'DIAMOND'),
    'root_taper': number(0.1, 1.0, 0.72),
    'tip_taper': number(0.05, 1.0, 0.09),
    'tip_collapse': boolean(False),
    'tip_collapse_start': number(0.05, 0.95, 0.65),
    'preserve_drawn_width': boolean(False),
    'compact_profile': boolean(False),
    'close_top_pole': boolean(False),
    'single_spine_width': number(0.0, 0.5, 0.0),
    'roll_deg': number(-180.0, 180.0, 0.0),
    'arch_ratio': number(-0.5, 0.5, 0.10),
    'root_exempt_v': number(0.0, 0.5, 0.0),
    'rigid_ring_clearance': boolean(False),
    'crown_normal_mix': number(0.0, 1.0, 0.0),
    'layer_name': nullable(text(64)),
    'live': boolean(False),
    'mirror_x': boolean(False),
    'custom_profile': nullable(enum(CUSTOM_PROFILE_PRESETS)),
    'profile_points': array(array(number(-2.0, 2.0), 2, 2), 0, 24, []),
    'profile_mid_points': array(array(number(-2.0, 2.0), 2, 2), 0, 24, []),
    'profile_tip_points': array(array(number(-2.0, 2.0), 2, 2), 0, 24, []),
    'curl_turns': number(-8.0, 8.0, 0.0),
    'curl_radius': number(0.0, 0.25, 0.018),
    'noise_amplitude': number(0.0, 0.15, 0.0),
    'noise_frequency': number(0.5, 24.0, 3.5),
    'split_end_v': number(0.0, 0.90, 0.0),
    'split_spread': number(0.004, 0.20, 0.028),
    'loop_guide_zs': array(number(-1000.0, 1000.0), 0, 16, []),
    'name': text(64, default='StylizedHairWall'),
    'alias': ALIAS,
})

STYLIZED_HAIR_BRAID_SCHEMA = obj({
    'curve': NULLABLE_POINTER,
    'guide_points': nullable(array(vector(), 2, MAX_POINTS_PER_CURVE)),
    'scalp_object': NULLABLE_POINTER,
    'collision_objects': array(POINTER, 0, 16, []),
    'link_count': integer(3, MAX_BRAID_LINKS, 14),
    'strands': integer(2, 4, 3),
    'width': number(0.004, 0.5, 0.055),
    'thickness': number(0.002, 0.5, 0.030),
    'twist_deg': number(-720.0, 720.0, 0.0),
    'weave_tightness': number(0.25, 1.5, 0.85),
    'root_taper': number(0.1, 1.0, 0.85),
    'tip_taper': number(0.05, 1.0, 0.14),
    'profile': enum(HAIR_PROFILES, 'OVAL'),
    'clearance_mm': number(0.0, 25.0, 2.0),
    'name': text(64, default='StylizedHairBraid'),
    'alias': ALIAS,
    'location': vector([0, 0, 0]),
    'rotation': ANGLES,
    'scale': SCALE,
})

STYLIZED_HAIR_HIGHLIGHT_SCHEMA = obj({
    'preset': enum(HIGHLIGHT_PRESET_NAMES, 'CRISP_COMB'),
    'hair_color': RGBA([0.18, 0.24, 0.52, 1.0]),
    'tip_color': NULLABLE_RGBA,
    'shadow_color': NULLABLE_RGBA,
    'highlight_color': NULLABLE_RGBA,
    'highlight_strength': nullable(number(0.0, 2.0)),
    'band_height': nullable(number(0.05, 0.95)),
    'band_width': nullable(number(0.02, 0.45)),
    'comb_breakup': nullable(number(0.0, 1.0)),
    'comb_frequency': nullable(number(2.0, 64.0)),
    'view_tilt': nullable(number(-1.0, 1.0)),
    'secondary_strength': nullable(number(0.0, 1.0)),
    'projection_mode': enum(PROJECTION_MODES, 'UV'),
    'head_center': nullable(vector()),
    'dome_height': number(0.05, 2.0, 0.24),
    'strand_crevice_strength': number(0.0, 1.0, 0.0),
    'material_name': text(64, default='StylizedHairHighlight'),
    'slot_index': nullable(integer(-1, 31)),
})

STYLIZED_HAIR_SPEC_SCHEMA = obj({
    'head_object': POINTER,
    'anatomy_colliders': array(POINTER, 0, 16, []),
    'cameras': array(POINTER, 1, 8, []),
    'camera_views': array(text(16), 1, 8, []),
    'construction_method': nullable(enum(HAIR_CONSTRUCTION_METHODS)),
    'spec_json': text(262144),
    'base_dir': nullable(text(512)),
    'persist_datablock': boolean(True),
    'name': text(64, default='StylizedHairSpec'),
    'alias': ALIAS,
})

HAIR_SCHEMAS = {
    'stylized_hair_panel': STYLIZED_HAIR_PANEL_SCHEMA,
    'stylized_hair_wall': STYLIZED_HAIR_WALL_SCHEMA,
    'stylized_hair_braid': STYLIZED_HAIR_BRAID_SCHEMA,
    'stylized_hair_highlight': STYLIZED_HAIR_HIGHLIGHT_SCHEMA,
    'stylized_hair_spec': STYLIZED_HAIR_SPEC_SCHEMA,
    'stylized_hair_texture': TEXTURE_SCHEMA,
}

HAIR_CREATE_KINDS = frozenset({'stylized_hair_panel', 'stylized_hair_wall', 'stylized_hair_braid', 'stylized_hair_spec'})

HAIR_MUTATIONS = {
    'stylized_hair_panel': ('object', 'mesh'),
    'stylized_hair_wall': ('object', 'mesh'),
    'stylized_hair_braid': ('object', 'mesh'),
    'stylized_hair_highlight': ('object', 'mesh', 'materials', 'modifiers', 'node_groups'),
    'stylized_hair_spec': ('object', 'mesh', 'materials', 'node_groups'),
    'stylized_hair_texture': ('object', 'mesh', 'materials', 'images'),
}

HAIR_CREATES = {
    'stylized_hair_panel': ['object', 'mesh'],
    'stylized_hair_wall': ['object', 'mesh'],
    'stylized_hair_braid': ['object', 'mesh'],
    'stylized_hair_highlight': ['material', 'node_group'],
    'stylized_hair_spec': ['object', 'mesh', 'material', 'node_group'],
    'stylized_hair_texture': ['material', 'image'],
}

HAIR_GEOMETRY_KEEPS = frozenset(HAIR_SCHEMAS)

HAIR_NOTES = {
    'stylized_hair_texture': (
        "Edit hair texture layers on a mesh material slot. STROKE takes stroke.points in normalized "
        "[u across, v root to tip] on one strand (UV islands in face order, zero based). TIP/ROOT fill "
        "to the edge, LOOP fills inside, LINE brushes. HIDE/REVEAL edit masks. ADD a GRADIENT, FILL or "
        "MARKS layer via settings.layer_type. settings.anchor clips to a lower layer by name. MOVE indexes "
        "from the bottom. Writes a separate UV atlas and packed image over the original shader."
    ),
    'stylized_hair_panel': (
        "stylized_hair_panel: builds a curved 3D Drawing Panel guide shell (FRONT_BANGS, SIDE_LOCKS, BACK_SHELL, "
        "CROWN_CAP, LAYER_SHELL, FREE_RIBBON) anchored to optional head_object with clearance_mm (up to 80mm for "
        "concentric multi-layer hair shells) so curves snap cleanly in 3D depth."
    ),
    'stylized_hair_wall': (
        "stylized_hair_wall: lofts 2+ curves/guide_points (or 1 spine with single_spine_width/split_end_v/custom_profile/"
        "curl_turns/noise_amplitude) into a stylized hair wall with tapered extrusion, razor tip_collapse, low-poly "
        "compact_profile, exact preserve_drawn_width, closed close_top_pole, custom 2D/3-stage profiles, procedural "
        "curls & noise, Y-branch split_end_v, loop_guide_zs alignment, non-destructive live sync, mirror_x symmetry, "
        "multi-mesh outward collision_objects (root_exempt_v & rigid_ring_clearance), crown_normal_mix, and Pose Lock."
    ),
    'stylized_hair_braid': (
        "stylized_hair_braid: sweeps a modular all-quad link-based braid array (2-4 strands, twist_deg, weave_tightness, "
        "root/tip taper, V-aligned UVs, multi-mesh collision_objects) along curve, guide_points, or a hanging spine."
    ),
    'stylized_hair_highlight': (
        "stylized_hair_highlight: builds an EEVEE Next & Cycles anime hair highlight material (root-tip ombre, optional "
        "strand_crevice_strength depth, UV or continuous HEAD_DOME angel-ring band, comb breakup, view_tilt) synced to "
        "Solid display; preserves outline ink slot."
    ),
    'stylized_hair_spec': (
        "stylized_hair_spec: declarative Spec-Only multi-layer hair builder supporting 3 selectable construction_method "
        "choices — offer the user this choice before building when unspecified: "
        "HYBRID_SHEETS (recommended default: relief-sculpted seamless crown/nape sheets + rounded nu=5 hero clumps), "
        "SCULPTED_SHEETS (HoYoverse-style smooth closed multi-tip sheets with clean low-seam UVs ideal for hand-painting "
        "/ texture-painting over or low mobile poly budgets + minimal accent locks), or "
        "LAYERED_CLUMPS (100% individual volumetric Big/Medium/Small nu=5 clumps for maximum 3D depth & per-lock physics). "
        "Set base_dir to the folder containing the spec for relative masks and check mask_warnings. "
        'Edit spec_json and preview. Set "silhouette_fairing":{"max_shift_mm":0} to locate sharp turns through '
        'sheet tips, then set a small positive budget on selected locks, e.g. {"max_shift_mm":2,"range_v":[0.5,1]}. '
        'On spline_3d, "face_view":{"view":"000","strength":0.7} rolls a lock toward a bound camera at build time. '
        'On sculpted_sheet, "prong_widths_mm":[24,16,7,0] sets independent end widths on a lock or strand. '
        'For strand_uv or anime_comb materials try "edge_ink_strength":0.65. '
        "Read silhouette_fairing.worst, silhouette_smoothness and hard_gates. Apply stores the spec on the root by "
        "default. Run the review CLI separately for rendered comparisons."
    ),
}

HAIR_ERGONOMIC_ENUMS = {
    'stylized_hair_panel': {
        'preset': frozenset(PANEL_PRESETS),
        'side': frozenset(PANEL_SIDES),
    },
    'stylized_hair_wall': {
        'profile': frozenset(HAIR_PROFILES),
        'custom_profile': frozenset(CUSTOM_PROFILE_PRESETS),
    },
    'stylized_hair_braid': {
        'profile': frozenset(HAIR_PROFILES),
    },
    'stylized_hair_highlight': {
        'preset': frozenset(HIGHLIGHT_PRESET_NAMES),
        'projection_mode': frozenset(PROJECTION_MODES),
    },
    'stylized_hair_spec': {
        'construction_method': frozenset(HAIR_CONSTRUCTION_METHODS),
    },
}

HAIR_RGBA_FIELDS = {
    'stylized_hair_highlight': ('hair_color', 'tip_color', 'shadow_color', 'highlight_color'),
}


def canonical_stylized_hair_wall(result, _raw):
    params = result['parameters']
    curves = params['curves']
    guides = params['guide_points']
    total = len(curves) + len(guides)
    if params['profile_points'] and len(params['profile_points']) < 3:
        raise ValueError('stylized_hair_wall profile_points requires at least 3 2D points')
    if params['profile_mid_points'] and len(params['profile_mid_points']) < 3:
        raise ValueError('stylized_hair_wall profile_mid_points requires at least 3 2D points')
    if params['profile_tip_points'] and len(params['profile_tip_points']) < 3:
        raise ValueError('stylized_hair_wall profile_tip_points requires at least 3 2D points')
    single_ok = (
        not params['cyclic_u'] and (
            float(params['single_spine_width']) > 1e-6
            or float(params['split_end_v']) > 1e-4
            or abs(float(params['curl_turns'])) > 1e-4
            or float(params['noise_amplitude']) > 1e-5
            or params['custom_profile'] is not None
            or len(params['profile_points']) >= 3
        )
    )
    min_curves = 1 if single_ok else 2
    if total < min_curves:
        raise ValueError(
            'stylized_hair_wall requires at least 2 total curves/guide_points (or 1 with single_spine_width > 0)'
        )
    if total > MAX_CURVES_PER_WALL:
        raise ValueError(f'stylized_hair_wall supports at most {MAX_CURVES_PER_WALL} curves/guide_points')
    if params['cyclic_u'] and total < 3:
        raise ValueError('stylized_hair_wall with cyclic_u=true requires at least 3 curves')
    if params['unpose_to_rest'] and (params['armature'] is None or params['scalp_object'] is None):
        raise ValueError('stylized_hair_wall unpose_to_rest requires both armature and scalp_object')


def canonical_stylized_hair_braid(result, _raw):
    params = result['parameters']
    if params['curve'] is not None and params['guide_points'] is not None:
        raise ValueError('stylized_hair_braid accepts either curve or guide_points, not both')


def canonical_stylized_hair_spec(result, _raw):
    import json
    from . import hair_sculpt_spec_runner as hrunner
    from .refusal_codes import RefusalError

    params = result['parameters']
    if len(params['cameras']) != len(params['camera_views']):
        raise ValueError('stylized_hair_spec cameras and camera_views must have equal length')
    if len(set(params['camera_views'])) != len(params['camera_views']):
        raise ValueError('stylized_hair_spec camera_views must be unique')
    try:
        parsed = json.loads(params['spec_json'])
    except (ValueError, TypeError) as err:
        raise ValueError(f'stylized_hair_spec spec_json is invalid JSON: {err}') from None
    if not isinstance(parsed, dict):
        raise ValueError('stylized_hair_spec spec_json must decode to a JSON object')
    # Inject placeholder head/cameras from the typed handles for pure-Python structural & anti-slab validation!
    probe = dict(parsed)
    probe.setdefault('head_object', 'head')
    probe['cameras'] = {vk: vk for vk in params['camera_views']}
    if params.get('construction_method') is not None:
        probe['construction_method'] = params['construction_method']
    try:
        hrunner.validate_hair_spec(probe)
    except RefusalError as err:
        raise ValueError(str(err)) from None


def hair_spec_rules():
    return {
        'stylized_hair_texture': lambda result, raw: validate_edit(result['parameters']),
        'stylized_hair_wall': canonical_stylized_hair_wall,
        'stylized_hair_braid': canonical_stylized_hair_braid,
        'stylized_hair_spec': canonical_stylized_hair_spec,
    }


def hair_references(kind, params):
    if kind == 'stylized_hair_panel':
        return [params['head_object']] if params['head_object'] is not None else []
    if kind == 'stylized_hair_wall':
        refs = list(params['curves'])
        if params['scalp_object'] is not None:
            refs.append(params['scalp_object'])
        if params['armature'] is not None:
            refs.append(params['armature'])
        refs.extend(params['collision_objects'])
        return refs
    if kind == 'stylized_hair_braid':
        refs = []
        if params['curve'] is not None:
            refs.append(params['curve'])
        if params['scalp_object'] is not None:
            refs.append(params['scalp_object'])
        refs.extend(params['collision_objects'])
        return refs
    if kind == 'stylized_hair_spec':
        return [params['head_object'], *params['anatomy_colliders'], *params['cameras']]
    return []


def hair_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind == 'stylized_hair_spec':
        import json
        try:
            parsed = json.loads(params['spec_json'])
            n_locks = sum(len(lay.get('locks', ())) for lay in parsed.get('layers', ()))
        except Exception:
            n_locks = 12
        n_locks = max(1, min(n_locks, 160))
        return n_locks * 110 + 480, n_locks * 220 + 960, n_locks * 110 + 480
    if kind == 'stylized_hair_panel':
        mult = 2 if (params['preset'] == 'SIDE_LOCKS' and params['side'] == 'BOTH') else 1
        su, sv = int(params['segments_u']), int(params['segments_v'])
        faces = su * sv * mult
        verts = (su + 1) * (sv + 1) * mult
        return verts, faces * 2 + (su + sv) * mult, faces
    if kind == 'stylized_hair_wall':
        n_u = max(4, len(params['curves']) + len(params['guide_points']))
        n_v = int(params['samples_v'])
        if float(params['extrude_thickness']) > 0.0:
            faces = 2 * n_u * (n_v - 1) + 2 * (n_v - 1) + 2 * n_u
            verts = 2 * (n_u + 1) * n_v
            return verts, faces * 2, faces
        faces = max(1, n_u - 1) * (n_v - 1)
        return n_u * n_v, faces * 2 + n_u + n_v, faces
    if kind == 'stylized_hair_braid':
        links = int(params['link_count']) * (2 if int(params['strands']) == 2 else 1)
        ring = 4 if params['profile'] in ('DIAMOND', 'FLAT_RIBBON') else 6
        caps = 1 if ring == 4 else 2
        faces = links * (ring * 6 + 2 * caps)
        verts = links * ring * 7
        return verts, faces * 2, faces
    return v, e, f
