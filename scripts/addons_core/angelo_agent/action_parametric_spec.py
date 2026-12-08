# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schemas, cross-field validation and work estimates for parametric lathe & sweep (no bpy).

Defines two deferred CREATE_KINDS:
- ``create_lathe``: parametric surface-of-revolution solid & hollow vessel generator
- ``create_sweep``: 3D path sweep, custom profile extrusion & loft with Bishop frames
"""

import math

from .action_parametric_checks import (
    is_simple_polyline_2d,
    lathe_pole_eps,
    sweep_station_count,
    validate_lathe_meridian,
    validate_sweep_path_3d,
)
from .action_schema_types import (
    ALIAS, ANGLES, SCALE, array, boolean, enum, integer, nullable, number, obj, text, vector,
)
from .action_selectors import AXES

SWEEP_INTERPOLATIONS = ('LINEAR', 'CATMULL_ROM')
SWEEP_PROFILES = ('CIRCLE', 'RECT', 'RING', 'ARCH', 'CHAMFER_RECT', 'I_BEAM', 'L_ANGLE')

_POINT_2D = array(number(-1000, 1000), 2, 2)

CREATE_LATHE_SCHEMA = obj({
    'name': text(default='Angelo Lathe'),
    'alias': ALIAS,
    'location': vector([0, 0, 0]),
    'rotation': ANGLES,
    'scale': SCALE,
    'profile': array(_POINT_2D, 2, 128),
    'segments': integer(3, 128, 32),
    'angle': number(0.01, 2 * math.pi + 1e-3, 2 * math.pi),
    'axis': enum(AXES, 'Z'),
    'closed_profile': boolean(False),
    'cap_ends': boolean(True),
    'thickness': number(0, 100, 0.0),
    'smooth': boolean(True),
    'smooth_angle_deg': number(0, 180, 35.0),
    'generate_uv': boolean(True),
}, ['profile'])

CREATE_SWEEP_SCHEMA = obj({
    'name': text(default='Angelo Sweep'),
    'alias': ALIAS,
    'location': vector([0, 0, 0]),
    'rotation': ANGLES,
    'scale': SCALE,
    'path': array(vector(limit=1000), 2, 128),
    'interpolation': enum(SWEEP_INTERPOLATIONS, 'LINEAR'),
    'path_subdivisions': integer(1, 16, 4),
    'closed_path': boolean(False),
    'profile_preset': nullable(enum(SWEEP_PROFILES), 'CIRCLE'),
    'profile_points': nullable(array(_POINT_2D, 3, 64)),
    'radius': number(1e-6, 1000, 0.1),
    'width': number(1e-6, 1000, 0.2),
    'height': number(1e-6, 1000, 0.2),
    'wall_thickness': number(1e-6, 1000, 0.03),
    'profile_segments': integer(3, 64, 16),
    'scale_start': number(0.001, 100, 1.0),
    'scale_end': number(0.001, 100, 1.0),
    'scale_curve': nullable(array(number(0.001, 100), 2, 32)),
    'twist': number(-8 * math.pi, 8 * math.pi, 0.0),
    'cap_ends': boolean(True),
    'smooth': boolean(True),
    'generate_uv': boolean(True),
}, ['path'])

PARAMETRIC_SCHEMAS = {
    'create_lathe': CREATE_LATHE_SCHEMA,
    'create_sweep': CREATE_SWEEP_SCHEMA,
}

PARAMETRIC_CREATE_KINDS = frozenset(PARAMETRIC_SCHEMAS)

PARAMETRIC_MUTATIONS = {
    'create_lathe': ('object', 'mesh'),
    'create_sweep': ('object', 'mesh'),
}

PARAMETRIC_CREATES = {
    'create_lathe': ['object', 'mesh'],
    'create_sweep': ['object', 'mesh'],
}

PARAMETRIC_NOTES = {
    'create_lathe': (
        "create_lathe: revolves a 2D [radius, height] profile around axis (X/Y/Z) with automatic pole welding "
        "(r <= 1e-6), optional watertight hollow wall offset (thickness > 0 for mugs/vases/bowls/glasses), "
        "partial-arc cut-plane caps, outward normals, sharp-angle auto-smooth and cylindrical UVMap."
    ),
    'create_sweep': (
        "create_sweep: sweeps a preset (CIRCLE/RECT/RING/ARCH/CHAMFER_RECT/I_BEAM/L_ANGLE) or custom 2D "
        "profile_points along a 3D LINEAR or CATMULL_ROM path using rotation-minimizing Bishop frames (zero "
        "180-degree inflection twist), clamped corner miters, taper/scale_curve, twist, watertight concave-safe "
        "caps and perimeter/arc-length UVMap."
    ),
}


def _poly_signed_area(pts):
    n = len(pts)
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))


def _dedup_2d(pts, closed=False, eps=1e-7):
    out = []
    for p in pts:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > eps:
            out.append((float(p[0]), float(p[1])))
    if closed and len(out) >= 2 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= eps:
        out.pop()
    return out


def _dedup_3d(pts, closed=False, eps=1e-7):
    out = []
    for p in pts:
        if not out or math.dist(p, out[-1]) > eps:
            out.append((float(p[0]), float(p[1]), float(p[2])))
    if closed and len(out) >= 2 and math.dist(out[0], out[-1]) <= eps:
        out.pop()
    return out


# Fixed full-revolution snap tolerance (~0.29 deg); partial-arc slits narrower than 0.005 rad close to 2*pi.
_LATHE_FULL_SNAP_TOL = 5e-3


def canonical_create_lathe(result, _raw):
    """Cross-field validation and fixed 0.005 rad full-revolution angle snapping for create_lathe."""
    params = result['parameters']
    if params['angle'] > 2.0 * math.pi or params['angle'] >= 2.0 * math.pi - _LATHE_FULL_SNAP_TOL:
        params['angle'] = 2.0 * math.pi
    profile = params['profile']
    for idx, pt in enumerate(profile):
        if pt[0] < 0.0:
            raise ValueError(f'create_lathe profile[{idx}][0] radius must be >= 0; {pt[0]:g} given')
    if not any(pt[0] > 1e-6 for pt in profile):
        raise ValueError('create_lathe profile requires at least one point with radius > 1e-6')
    clean = _dedup_2d(profile, closed=params['closed_profile'])
    pole_eps = lathe_pole_eps(clean)
    snapped = _dedup_2d([(0.0 if r <= pole_eps else r, h) for r, h in clean], closed=params['closed_profile'])
    if params['closed_profile']:
        if params['thickness'] > 0.0:
            raise ValueError('create_lathe thickness cannot be combined with closed_profile=True')
        if len(snapped) < 3 or abs(_poly_signed_area(snapped)) <= 1e-10:
            raise ValueError('create_lathe closed_profile requires at least 3 non-collinear points')
        validate_lathe_meridian([snapped], True, pole_eps, require_solid=True)
    else:
        if len(snapped) < 2:
            raise ValueError('create_lathe profile requires at least 2 distinct points')
        if params['thickness'] == 0.0:
            meridian = list(snapped)
            if params['cap_ends']:
                if meridian[0][0] > pole_eps:
                    meridian = [(0.0, meridian[0][1])] + meridian
                if meridian[-1][0] > pole_eps:
                    meridian = meridian + [(0.0, meridian[-1][1])]
            validate_lathe_meridian([meridian], False, pole_eps, require_solid=bool(params['cap_ends']))
        else:
            from .action_parametric_math import offset_lathe_profile
            validate_lathe_meridian([snapped], False, pole_eps, require_solid=False)
            offset_lathe_profile(snapped, float(params['thickness']))


def canonical_create_sweep(result, raw):
    """Cross-field validation for create_sweep (mutually exclusive profile_preset vs profile_points)."""
    params = result['parameters']
    raw_params = raw.get('parameters') if isinstance(raw, dict) else {}
    explicit_preset = (
        isinstance(raw_params, dict)
        and 'profile_preset' in raw_params
        and raw_params['profile_preset'] is not None
    )
    has_points = params['profile_points'] is not None
    if has_points and explicit_preset:
        raise ValueError('create_sweep cannot specify both profile_preset and profile_points')
    if has_points:
        params['profile_preset'] = None
        clean_prof = _dedup_2d(params['profile_points'], closed=True)
        if len(clean_prof) < 3 or abs(_poly_signed_area(clean_prof)) <= 1e-10:
            raise ValueError('create_sweep profile_points requires at least 3 non-collinear 2D points')
        if not is_simple_polyline_2d(clean_prof, closed=True):
            raise ValueError('create_sweep profile_points must be a simple non-self-intersecting polygon')
    elif params['profile_preset'] is None:
        raise ValueError('create_sweep requires either profile_preset or profile_points')

    if params['profile_preset'] == 'RING' and params['wall_thickness'] >= params['radius'] - 1e-6:
        raise ValueError('create_sweep RING wall_thickness must be strictly less than radius')

    if params['closed_path']:
        sc_curve = params['scale_curve']
        if sc_curve is not None:
            if abs(float(sc_curve[0]) - float(sc_curve[-1])) > 1e-6:
                raise ValueError('create_sweep closed_path requires periodic scale_curve (first and last values must match)')
        elif abs(float(params['scale_start']) - float(params['scale_end'])) > 1e-6:
            raise ValueError('create_sweep closed_path requires scale_start == scale_end to avoid a closing seam step')
        tw = float(params['twist'])
        if abs(tw) > 1e-6:
            turns = tw / (2.0 * math.pi)
            if abs(turns - round(turns)) > 1e-5:
                raise ValueError('create_sweep closed_path requires twist to be an integer multiple of 2*pi')

    clean_path = _dedup_3d(params['path'], closed=params['closed_path'])
    if params['closed_path'] and len(clean_path) < 3:
        raise ValueError('create_sweep closed_path requires at least 3 distinct path points')
    if len(clean_path) < 2:
        raise ValueError('create_sweep path requires at least 2 distinct points')
    validate_sweep_path_3d(clean_path, closed=params['closed_path'])


def parametric_spec_rules():
    return {
        'create_lathe': canonical_create_lathe,
        'create_sweep': canonical_create_sweep,
    }


def lathe_counts(params):
    """Conservative upper-bound (vertices, edges, faces) for create_lathe before BMesh allocation."""
    m = len(params['profile'])
    if params['thickness'] > 0.0:
        m = 2 * m + 2
    elif params['cap_ends'] and not params['closed_profile']:
        m = m + 2
    segs = params['segments']
    full = abs(params['angle'] - 2.0 * math.pi) <= 1e-5
    slices = segs if full else (segs + 1)
    closed_or_thick = params['closed_profile'] or params['thickness'] > 0.0
    meridian_segs = m if closed_or_thick else max(1, m - 1)
    verts = slices * m + 2
    side_faces = segs * meridian_segs
    cap_faces = 0 if full or not params['cap_ends'] else 2 * max(1, m)
    faces = side_faces + cap_faces
    ring_edges = segs * m
    longitudinal_edges = slices * meridian_segs
    cap_edges = 0 if full or not params['cap_ends'] else 2 * max(0, m - 2)
    edges = ring_edges + longitudinal_edges + cap_edges
    return verts, edges, faces


def sweep_counts(params):
    """Conservative upper-bound (vertices, edges, faces) for create_sweep before BMesh allocation."""
    n_ctrl = len(params['path'])
    closed = params['closed_path']
    if params['interpolation'] == 'CATMULL_ROM':
        sub = params['path_subdivisions']
        n_base = (n_ctrl * sub) if closed else ((n_ctrl - 1) * sub + 1)
    else:
        n_base = n_ctrl
    n_stations = sweep_station_count(n_base, params['twist'], params['scale_curve'])
    if params['profile_points'] is not None:
        p_verts = len(params['profile_points'])
        is_ring = False
    else:
        preset = params['profile_preset']
        p_seg = params['profile_segments']
        is_ring = (preset == 'RING')
        p_verts = {
            'CIRCLE': p_seg,
            'RECT': 4,
            'RING': 2 * p_seg,
            'ARCH': max(3, p_seg // 2) + 3,
            'CHAMFER_RECT': 8,
            'I_BEAM': 12,
            'L_ANGLE': 6,
        }[preset]
    n_spans = n_stations if closed else max(1, n_stations - 1)
    verts = n_stations * p_verts
    side_faces = n_spans * p_verts
    cap_faces = 0
    cap_edges = 0
    if not closed and params['cap_ends']:
        if is_ring:
            cap_faces = 2 * (p_verts // 2)
            cap_edges = 2 * (p_verts // 2)
        else:
            cap_faces = 2 * max(1, p_verts - 2)
            cap_edges = 2 * max(0, p_verts - 3)
    faces = side_faces + cap_faces
    edges = n_stations * p_verts + n_spans * p_verts + cap_edges
    return verts, edges, faces


def parametric_counts(kind, params):
    if kind == 'create_lathe':
        return lathe_counts(params)
    return sweep_counts(params)
