# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Canonical validation rules, references, and work-count estimators for Stylized Hair ops (pure Python)."""

from .hair_texture_spec import validate_edit

MAX_CURVES_PER_WALL = 32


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
    if params.get('patch_ops'):
        if params.get('target_root') is None:
            raise ValueError('stylized_hair_spec patch_ops requires target_root')
        try:
            ops = json.loads(params['patch_ops'])
        except (ValueError, TypeError) as err:
            raise ValueError(f'stylized_hair_spec patch_ops is invalid JSON: {err}') from None
        if not isinstance(ops, list) or not ops:
            raise ValueError('stylized_hair_spec patch_ops must decode to a non-empty JSON array')
        return
    if params.get('head_object') is None:
        raise ValueError('stylized_hair_spec requires head_object unless patch_ops is set')
    if not params.get('spec_json'):
        raise ValueError('stylized_hair_spec requires spec_json unless patch_ops is set')
    if not params['cameras']:
        raise ValueError('stylized_hair_spec requires at least 1 camera unless patch_ops is set')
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
    probe = dict(parsed, cameras={vk: vk for vk in params['camera_views']})
    probe.setdefault('head_object', 'head')
    if params.get('construction_method') is not None:
        probe['construction_method'] = params['construction_method']
    try:
        hrunner.validate_hair_spec(probe)
    except RefusalError as err:
        raise ValueError(str(err)) from None


def canonical_stylized_hair_panel(result, _raw):
    params = result['parameters']
    op = str(params.get('operation') or 'CREATE').upper()
    if op in ('SHAPE_POINTS', 'PAINT_STRAND', 'ERASE_STRAND') and params.get('panel_object') is None:
        raise ValueError(f'stylized_hair_panel {op} requires panel_object')
    if op == 'PAINT_STRAND':
        pts = params.get('points_uv') or ()
        need = 3 if params.get('outline_fill') else 2
        if len(pts) < need:
            raise ValueError(f'stylized_hair_panel PAINT_STRAND requires at least {need} points_uv')
    elif op == 'ERASE_STRAND':
        if not params.get('strand_id') and not (params.get('points_uv') or ()):
            raise ValueError('stylized_hair_panel ERASE_STRAND requires strand_id or points_uv')
    elif op == 'COMPILE_LOCKS':
        pobjs = list(params.get('panel_objects') or ())
        if len(set(pobjs)) != len(pobjs):
            raise ValueError('stylized_hair_panel COMPILE_LOCKS panel_objects must not contain duplicates')
    elif op == 'SKETCH_PLAN':
        if params.get('clear_sketch') and (params.get('strokes_world') or ()):
            raise ValueError('stylized_hair_panel SKETCH_PLAN cannot combine clear_sketch=True with strokes_world')
    elif op == 'MIGRATE_SUBASSEMBLY':
        sb = (params.get('source_blend') or '').strip()
        if sb and not sb.lower().endswith('.blend'):
            raise ValueError('stylized_hair_panel MIGRATE_SUBASSEMBLY source_blend must end with .blend')


def hair_spec_rules():
    return {
        'stylized_hair_panel': canonical_stylized_hair_panel,
        'stylized_hair_texture': lambda result, raw: validate_edit(result['parameters']),
        'stylized_hair_wall': canonical_stylized_hair_wall,
        'stylized_hair_braid': canonical_stylized_hair_braid,
        'stylized_hair_spec': canonical_stylized_hair_spec,
    }


def hair_written_extra(kind, params):
    """Existing object references mutated in-place by hair operations with target=None."""
    if kind == 'stylized_hair_panel':
        op = str(params.get('operation') or 'CREATE').upper()
        if op in ('SHAPE_POINTS', 'PAINT_STRAND', 'ERASE_STRAND') and params.get('panel_object') is not None:
            return [params['panel_object']]
    if kind == 'stylized_hair_spec' and params.get('patch_ops') and params.get('target_root') is not None:
        return [params['target_root']]
    return []


def hair_references(kind, params):
    if kind == 'stylized_hair_panel':
        refs = [params[k] for k in ('head_object', 'panel_object') if params.get(k) is not None]
        return [*refs, *(params.get('panel_objects') or ())]
    if kind == 'stylized_hair_wall':
        opt = [params[k] for k in ('scalp_object', 'armature') if params[k] is not None]
        return [*params['curves'], *opt, *params['collision_objects']]
    if kind == 'stylized_hair_braid':
        opt = [params[k] for k in ('curve', 'scalp_object') if params[k] is not None]
        return [*opt, *params['collision_objects']]
    if kind == 'stylized_hair_spec':
        return [r for r in (params.get('head_object'), *params['anatomy_colliders'], *params['cameras'], params.get('target_root')) if r is not None]
    return []


def hair_work_counts(kind, params, base_counts):
    v, e, f = base_counts
    if kind == 'stylized_hair_spec':
        import json
        try:
            n_locks = sum(len(lay.get('locks', ())) for lay in json.loads(params['spec_json']).get('layers', ()))
        except Exception:
            n_locks = 12
        n_locks = max(1, min(n_locks, 160))
        return n_locks * 110 + 480, n_locks * 220 + 960, n_locks * 110 + 480
    if kind == 'stylized_hair_panel':
        op = str(params.get('operation') or 'CREATE').upper()
        if op == 'INSPECT':
            return 0, 0, 0
        if op == 'SKETCH_PLAN':
            return (0, 0, 0) if params.get('clear_sketch') else (64, 60, 0)
        if op == 'HEAD_PROXY':
            return 340, 680, 340
        if op in ('SHAPE_POINTS', 'PAINT_STRAND', 'ERASE_STRAND'):
            return v, e, f
        if op == 'COMPILE_LOCKS':
            n_p = max(1, len(params.get('panel_objects') or ()) or (1 if params.get('panel_object') else 1))
            return n_p * 320, n_p * 640, n_p * 320
        if op == 'MIGRATE_SUBASSEMBLY':
            return 640, 1280, 640
        mult = 2 if (params['preset'] == 'SIDE_LOCKS' and params['side'] == 'BOTH') else 1
        su, sv = int(params['segments_u']), int(params['segments_v'])
        faces = su * sv * mult
        return (su + 1) * (sv + 1) * mult, faces * 2 + (su + sv) * mult, faces
    if kind == 'stylized_hair_wall':
        n_u, n_v = max(4, len(params['curves']) + len(params['guide_points'])), int(params['samples_v'])
        if float(params['extrude_thickness']) > 0.0:
            faces = 2 * n_u * (n_v - 1) + 2 * (n_v - 1) + 2 * n_u
            return 2 * (n_u + 1) * n_v, faces * 2, faces
        faces = max(1, n_u - 1) * (n_v - 1)
        return n_u * n_v, faces * 2 + n_u + n_v, faces
    if kind == 'stylized_hair_braid':
        links = int(params['link_count']) * (2 if int(params['strands']) == 2 else 1)
        ring = 4 if params['profile'] in ('DIAMOND', 'FLAT_RIBBON') else 6
        faces = links * (ring * 6 + 2 * (1 if ring == 4 else 2))
        return links * ring * 7, faces * 2, faces
    return v, e, f
