# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed schema, pure projective camera framing math, and presets for ``scene_studio_setup`` (no bpy)."""

import math

from .action_camera_light_spec import look_at_euler
from .action_schema_types import ALIAS, POINTER, array, boolean, enum, integer, nullable, number, obj, text

STUDIO_PRESETS = ('PRODUCT_STUDIO', 'DRAMATIC_RIM', 'SOFT_DAYLIGHT', 'DARK_SHOWCASE', 'JEWELRY_MACRO', 'CAMERA_ONLY')
BACKDROP_MODES = ('NONE', 'CYCLORAMA', 'FLOOR_ONLY')
COLOR_MANAGEMENT_MODES = ('KEEP', 'AGX_DEFAULT', 'AGX_PUNCHY', 'AGX_HIGH_CONTRAST')

COLOR_MANAGEMENT_TARGETS = {
    'AGX_DEFAULT': ('AgX', 'None'),
    'AGX_PUNCHY': ('AgX', 'AgX - Punchy'),
    'AGX_HIGH_CONTRAST': ('AgX', 'AgX - High Contrast'),
}

# Preset definitions: backdrop RGBA, and 3 camera-relative softboxes
# (suffix, azimuth_offset_deg, elevation_deg, dist_mult, size_w_mult, size_h_mult, irradiance, rgb).
# Irradiance scales by 4 * pi * d^2 so exposure stays consistent from 1 cm jewelry to 20 m vehicles.
STUDIO_PRESET_CONFIGS = {
    'PRODUCT_STUDIO': {
        'backdrop_color': (0.78, 0.78, 0.80, 1.0),
        'lights': (
            ('KeySoftbox', -42.0, 38.0, 1.15, 1.7, 1.3, 1.85, (1.0, 0.97, 0.93)),
            ('FillSoftbox', 52.0, 18.0, 1.25, 2.2, 1.5, 0.75, (0.86, 0.93, 1.0)),
            ('RimSoftbox', 155.0, 42.0, 1.15, 1.5, 0.9, 1.45, (1.0, 0.98, 0.95)),
        ),
    },
    'DRAMATIC_RIM': {
        'backdrop_color': (0.12, 0.13, 0.15, 1.0),
        'lights': (
            ('KeySoftbox', -58.0, 32.0, 1.10, 1.2, 1.0, 2.20, (1.0, 0.93, 0.86)),
            ('FillSoftbox', 60.0, 14.0, 1.35, 1.8, 1.2, 0.25, (0.72, 0.84, 1.0)),
            ('RimSoftbox', 168.0, 36.0, 1.05, 1.4, 0.7, 3.20, (0.94, 0.97, 1.0)),
        ),
    },
    'SOFT_DAYLIGHT': {
        'backdrop_color': (0.88, 0.87, 0.85, 1.0),
        'lights': (
            ('KeySoftbox', -32.0, 54.0, 1.25, 2.6, 2.2, 1.75, (1.0, 0.99, 0.96)),
            ('FillSoftbox', 48.0, 26.0, 1.30, 2.8, 2.0, 1.05, (0.84, 0.92, 1.0)),
            ('RimSoftbox', 148.0, 48.0, 1.25, 1.9, 1.2, 0.90, (1.0, 0.98, 0.94)),
        ),
    },
    'DARK_SHOWCASE': {
        'backdrop_color': (0.05, 0.05, 0.06, 1.0),
        'lights': (
            ('KeySoftbox', -48.0, 44.0, 1.10, 1.5, 1.1, 2.40, (1.0, 0.98, 0.95)),
            ('FillSoftbox', 58.0, 16.0, 1.35, 1.6, 1.2, 0.30, (0.78, 0.86, 1.0)),
            ('RimSoftbox', -160.0, 30.0, 1.08, 1.3, 0.8, 2.80, (0.90, 0.95, 1.0)),
        ),
    },
    'JEWELRY_MACRO': {
        'backdrop_color': (0.03, 0.03, 0.035, 1.0),
        'lights': (
            ('KeyStrip', -45.0, 52.0, 1.05, 0.65, 2.2, 2.85, (1.0, 0.98, 0.96)),
            ('CrownKicker', 12.0, 78.0, 1.10, 1.1, 1.1, 2.10, (1.0, 1.0, 1.0)),
            ('FillStrip', 62.0, 22.0, 1.20, 0.55, 1.9, 0.85, (0.88, 0.94, 1.0)),
            ('RimStrip', 155.0, 38.0, 1.05, 1.4, 0.5, 3.10, (0.96, 0.98, 1.0)),
        ),
    },
    'CAMERA_ONLY': {
        'backdrop_color': (0.78, 0.78, 0.80, 1.0),
        'lights': (),
    },
}
from . import read_only as _read_only  # noqa: E402
STUDIO_PRESET_CONFIGS = _read_only.frozen(STUDIO_PRESET_CONFIGS)

SCENE_STUDIO_SETUP_SCHEMA = obj({
    'subjects': dict(array(POINTER, 1, 32), uniqueItems=True),
    'preset': enum(STUDIO_PRESETS, 'PRODUCT_STUDIO'),
    'lens': number(12, 250, 50.0),
    'azimuth_deg': number(-360, 360, 35.0),
    'elevation_deg': number(-85, 85, 22.0),
    'fill_ratio': number(0.3, 0.95, 0.72),
    'make_active_camera': boolean(True),
    'camera_name': text(63, default='Studio Camera'),
    'camera_alias': ALIAS,
    'backdrop': enum(BACKDROP_MODES, 'CYCLORAMA'),
    'backdrop_color': nullable(array(number(0, 1), 4, 4)),
    'include_lights': boolean(True),
    'turntable_frames': nullable(integer(12, 1000)),
    'color_management': enum(COLOR_MANAGEMENT_MODES, 'KEEP'),
    'prefix': text(32, default='Studio'),
}, ['subjects'])

STUDIO_MUTATIONS = {'scene_studio_setup': ('scene',)}
STUDIO_CREATES = {'scene_studio_setup': ['object', 'camera', 'light', 'mesh', 'material', 'action_if_absent']}
STUDIO_NOTE = (
    "scene_studio_setup: targets the scene handle (auto-bound when omitted) with subjects (1..32 read-only pointers) "
    "to build an exact projectively framed hero camera (filling fill_ratio of render resolution, full-orbit safe when "
    "turntable_frames is set), curved cyclorama or floor seated just below subjects_min_z, inverse-square camera-relative "
    "softbox rig (rotating with camera on turntable), optional 360-degree linear seamless turntable pivot/keyframes, "
    "and AgX color management. preset='CAMERA_ONLY' builds only the camera (+ turntable)."
)


def studio_references(params):
    """Read-only subject object references of ``scene_studio_setup``."""
    return list(params.get('subjects') or ())


def studio_resource_overrides(params):
    """Dynamic ``(mutates, creates, properties)`` for ``scene_studio_setup``."""
    creates = ['object', 'camera']
    if params['preset'] != 'CAMERA_ONLY':
        if params['include_lights']:
            creates.append('light')
        if params['backdrop'] != 'NONE':
            creates.extend(['mesh', 'material'])
    if params['turntable_frames'] is not None:
        creates.append('action_if_absent')
    props = []
    if params['color_management'] != 'KEEP':
        props.extend(['view_settings.view_transform', 'view_settings.look'])
    if params['turntable_frames'] is not None:
        props.extend(['frame_end', 'frame_step'])
    if params['preset'] == 'JEWELRY_MACRO':
        props.extend(['cycles.max_bounces', 'cycles.transmission_bounces', 'cycles.glossy_bounces'])
    if params['make_active_camera']:
        props.append('camera')
    return ['scene'], creates, props


def studio_prefix_suffixes(params):
    """Exact name suffixes appended to ``prefix`` for the chosen ``scene_studio_setup`` options."""
    suffixes = []
    preset = params['preset']
    if preset != 'CAMERA_ONLY':
        if params['backdrop'] == 'CYCLORAMA':
            suffixes.extend(('_Cyclorama', '_BackdropMat'))
        elif params['backdrop'] == 'FLOOR_ONLY':
            suffixes.extend(('_Floor', '_BackdropMat'))
        if params['include_lights']:
            suffixes.extend(f'_{spec[0]}' for spec in STUDIO_PRESET_CONFIGS[preset]['lights'])
    if params['turntable_frames'] is not None:
        suffixes.append('_TurntablePivot')
    return tuple(suffixes)


def canonical_scene_studio_setup(result, _raw):
    """Cross-field validation for ``scene_studio_setup``."""
    params = result['parameters']
    if result['target'] in params['subjects']:
        raise ValueError('scene_studio_setup subjects must be scene objects, not the scene handle')
    if len(params['camera_name'].encode('utf-8')) > 63:
        raise ValueError('scene_studio_setup camera_name exceeds Blender 63-byte ID name limit')
    suffixes = studio_prefix_suffixes(params)
    if suffixes:
        max_prefix_bytes = 63 - max(len(s.encode('utf-8')) for s in suffixes)
        if len(params['prefix'].encode('utf-8')) > max_prefix_bytes:
            raise ValueError(
                f'scene_studio_setup prefix exceeds {max_prefix_bytes} UTF-8 bytes '
                f'(suffixed rig names must fit Blender 63-byte ID name limit)'
            )
    return params


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(v):
    length = math.sqrt(_dot(v, v))
    return (v[0] / length, v[1] / length, v[2] / length) if length > 1e-12 else (0.0, 0.0, 1.0)


def _view_basis(az_deg, el_deg):
    az = math.radians(float(az_deg))
    el = math.radians(float(el_deg))
    # Azimuth 0, elevation 0 places camera on -Y looking toward +Y; positive azimuth orbits toward +X.
    view_dir = (math.cos(el) * math.sin(az), -math.cos(el) * math.cos(az), math.sin(el))
    forward = (-view_dir[0], -view_dir[1], -view_dir[2])
    right = _norm(_cross(forward, (0.0, 0.0, 1.0)))
    up = _norm(_cross(right, forward))
    return view_dir, right, up


def _solve_azimuth_dist(corners, radius, view_dir, right, up, tan_hx, tan_hy, target_fill):
    proj = [(_dot(c, right), _dot(c, up), _dot(c, view_dir)) for c in corners]
    w_max = max(w for _u, _v, w in proj)
    d_safe = w_max + max(1e-6, 0.05 * radius)
    # Prevent any corner from clipping past 98% of the half-frame even at extreme wide lenses.
    d_noclip = max(
        max(w + abs(u) / (0.98 * tan_hx), w + abs(v) / (0.98 * tan_hy))
        for u, v, w in proj
    )
    d_lo = max(d_safe, d_noclip)

    def _fill_at(dist):
        xs = [u / ((dist - w) * tan_hx) for u, _v, w in proj]
        ys = [v / ((dist - w) * tan_hy) for _u, v, w in proj]
        fill_x = 0.5 * (max(xs) - min(xs))
        fill_y = 0.5 * (max(ys) - min(ys))
        max_ndc = max(max(abs(x) for x in xs), max(abs(y) for y in ys))
        return max(fill_x, fill_y), max_ndc

    fill_lo, _ndc_lo = _fill_at(d_lo)
    if fill_lo <= target_fill:
        dist = d_lo
    else:
        d_hi = max(d_lo * 2.0, d_lo + radius * 2.0)
        while _fill_at(d_hi)[0] > target_fill and d_hi < 90000.0:
            d_hi *= 2.0
        lo, hi = d_lo, d_hi
        for _ in range(48):
            mid = 0.5 * (lo + hi)
            if _fill_at(mid)[0] > target_fill:
                lo = mid
            else:
                hi = mid
        dist = hi
    return dist, w_max, _fill_at


def compute_studio_framing(bmin, bmax, lens, azimuth_deg, elevation_deg, fill_ratio,
                           res_x=1920.0, res_y=1080.0, sensor_width=36.0, sensor_height=24.0,
                           sensor_fit='AUTO', turntable=False):
    """Exact projective perspective camera placement over all 8 world AABB corners (pure Python).

    When ``turntable=True``, solves across the full 360-degree azimuth orbit so elongated
    subjects remain uncropped at every turntable angle while honoring ``fill_ratio``.
    """
    center = [0.5 * (bmin[i] + bmax[i]) for i in range(3)]
    extents = [max(0.0, bmax[i] - bmin[i]) for i in range(3)]
    half = [e * 0.5 for e in extents]
    # Degenerate zero-volume subject fallback (e.g. an Empty): frame a unit-half-extent cube around center.
    if max(half) < 1e-7:
        half = [0.5, 0.5, 0.5]
        extents = [1.0, 1.0, 1.0]
    span = max(extents)
    radius = 0.5 * math.sqrt(sum(e * e for e in extents))

    aspect = float(res_x) / max(1.0, float(res_y))
    if sensor_fit == 'HORIZONTAL' or (sensor_fit == 'AUTO' and res_x >= res_y):
        eff_w = float(sensor_width)
        eff_h = eff_w / aspect
    else:
        eff_h = float(sensor_width) if sensor_fit == 'AUTO' else float(sensor_height)
        eff_w = eff_h * aspect
    tan_hx = (eff_w * 0.5) / float(lens)
    tan_hy = (eff_h * 0.5) / float(lens)

    corners = [
        (sx * half[0], sy * half[1], sz * half[2])
        for sx in (-1.0, 1.0) for sy in (-1.0, 1.0) for sz in (-1.0, 1.0)
    ]
    target_fill = float(fill_ratio)
    view_dir, right, up = _view_basis(azimuth_deg, elevation_deg)
    dist, w_max, fill_fn0 = _solve_azimuth_dist(corners, radius, view_dir, right, up, tan_hx, tan_hy, target_fill)

    if turntable:
        fill_fns = [fill_fn0]
        max_w = w_max
        for step in range(1, 72):
            vd_k, r_k, u_k = _view_basis(float(azimuth_deg) + step * 5.0, elevation_deg)
            d_k, w_k, fn_k = _solve_azimuth_dist(corners, radius, vd_k, r_k, u_k, tan_hx, tan_hy, target_fill)
            if d_k > dist:
                dist = d_k
            if w_k > max_w:
                max_w = w_k
            fill_fns.append(fn_k)
        w_max = max_w
        orbit_evals = [fn(dist) for fn in fill_fns]
        achieved_fill = max(e[0] for e in orbit_evals)
        max_ndc = max(e[1] for e in orbit_evals)
    else:
        achieved_fill, max_ndc = fill_fn0(dist)

    cam_loc = [center[i] + dist * view_dir[i] for i in range(3)]
    cam_rot = list(look_at_euler(cam_loc, center))
    near_clearance = max(1e-6, dist - w_max)
    clip_start = max(1e-6, min(0.1, near_clearance * 0.25))
    clip_end = max(1000.0, dist + 20.0 * radius)
    return {
        'center': center,
        'radius': radius,
        'span': span,
        'distance': dist,
        'camera_location': cam_loc,
        'camera_rotation': cam_rot,
        'clip_start': clip_start,
        'clip_end': clip_end,
        'view_dir': view_dir,
        'right': right,
        'up': up,
        'projected_fill': achieved_fill,
        'max_ndc': max_ndc,
    }


def compute_softbox_specs(center, radius, cam_dist, azimuth_deg, preset_name, prefix):
    """Compute world position, Euler aim, size, and inverse-square energy for preset softboxes."""
    cfg = STUDIO_PRESET_CONFIGS[preset_name]
    results = []
    for suffix, az_off_deg, el_deg, d_mult, w_mult, h_mult, irrad, rgb in cfg['lights']:
        az = math.radians(float(azimuth_deg) + az_off_deg)
        el = math.radians(el_deg)
        d = max(2.5 * radius, 0.85 * cam_dist) * d_mult
        pos = [
            center[0] + d * math.cos(el) * math.sin(az),
            center[1] - d * math.cos(el) * math.cos(az),
            center[2] + d * math.sin(el),
        ]
        rot = list(look_at_euler(pos, center))
        size_x = max(1e-3, radius * w_mult)
        size_y = max(1e-3, radius * h_mult)
        energy = min(1_000_000.0, max(1e-4, irrad * 4.0 * math.pi * d * d))
        results.append({
            'name': f'{prefix}_{suffix}',
            'location': pos,
            'rotation': rot,
            'size': size_x,
            'size_y': size_y,
            'energy': energy,
            'color': list(rgb),
        })
    return results
