# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Declarative spatial placement (object_align) and bounded Blender geometric inspection.

Pure NumPy triangle kernels live in ``action_spatial_section`` and ``action_spatial_clearance`` and are re-exported here.
Blender entry points share one evaluated-geometry helper honoring modifiers, shape keys,
virtual parent deformation, Edit Mode guards, world transforms, negative-scale winding,
and ``ValidationReader`` observability/work budgets.
"""

import math
import numpy as np

from .action_schema_types import MAX_FACES, MAX_VERTICES
from .action_spatial_clearance import (  # noqa: F401 - re-exported for callers & tests.
    mesh_clearance_triangles,
    winding_numbers,
)
from .action_spatial_section import mesh_section_triangles  # noqa: F401 - re-exported for callers & tests.
from .check_defaults import value_tolerance
from .refusal_codes import RefusalError
from .validation_reader import Inconclusive, Unobservable, deformed as _is_deformed
from . import mesh_buffers

_MAX_CORNERS = MAX_FACES * 8
_MAX_TRIS = MAX_FACES * 4


def _check_mesh_budget(mesh, *, for_verify=False):
    nv = len(mesh.vertices)
    nf = len(mesh.polygons)
    nl = len(mesh.loops)
    pred_tris = max(0, nl - 2 * nf) if nf else 0
    if nv > MAX_VERTICES or nf > MAX_FACES or nl > _MAX_CORNERS or pred_tris > _MAX_TRIS:
        msg = 'Mesh exceeds bounded spatial inspection limits'
        raise Inconclusive(msg) if for_verify else RefusalError(msg, code='LIMIT_EXCEEDED')


def _extract_world_triangles(obj, depsgraph=None, *, reader=None):
    """Extract world-space (N, 3, 3) float64 triangles with consistent outward winding."""
    for_verify = reader is not None
    if obj.type != 'MESH' or obj.data is None:
        msg = 'Spatial mesh inspection requires a MESH object'
        raise Inconclusive(msg) if for_verify else RefusalError(msg, code='VALIDATION')
    if for_verify:
        cache = reader.__dict__.setdefault('_spatial_tris', {})
        uid = obj.session_uid
        if uid in cache:
            return cache[uid]
        if getattr(obj, 'mode', 'OBJECT') == 'EDIT':
            raise Inconclusive('Edit-mode mesh cannot be observed by read-only spatial verification')
        needs_eval = _is_deformed(obj)
        if needs_eval and not reader.evaluated(obj):
            raise Inconclusive('Deformed mesh %r is not evaluated in this depsgraph' % obj.name[:64])
        try:
            mat = np.asarray(reader.world_matrix(obj), dtype=np.float64)
        except Unobservable as error:
            raise Inconclusive(str(error)) from error
    else:
        needs_eval = _is_deformed(obj)
        mat = None

    eval_obj = None
    mesh = obj.data
    try:
        if needs_eval and depsgraph is not None:
            eval_obj = obj.evaluated_get(depsgraph)
            if mat is None:
                mat = np.asarray(eval_obj.matrix_world, dtype=np.float64)
            # Check evaluated mesh counts before to_mesh() when available directly on eval_obj.data.
            pre_data = getattr(eval_obj, 'data', None)
            if pre_data is not None and hasattr(pre_data, 'vertices') and hasattr(pre_data, 'polygons'):
                _check_mesh_budget(pre_data, for_verify=for_verify)
            mesh = eval_obj.to_mesh()
            if mesh is None:
                return np.zeros((0, 3, 3), dtype=np.float64)
        elif mat is None:
            mat = np.asarray(obj.matrix_world, dtype=np.float64)

        _check_mesh_budget(mesh, for_verify=for_verify)
        n_verts = len(mesh.vertices)
        n_polys = len(mesh.polygons)
        if n_verts == 0 or n_polys == 0:
            empty = np.zeros((0, 3, 3), dtype=np.float64)
            if for_verify:
                cache[uid] = empty
            return empty
        if for_verify:
            reader.spend(n_verts + len(mesh.loops))
        mesh.calc_loop_triangles()
        n_tris = len(mesh.loop_triangles)
        if n_tris > _MAX_TRIS:
            msg = 'Triangulated mesh exceeds bounded spatial inspection limits'
            raise Inconclusive(msg) if for_verify else RefusalError(msg, code='LIMIT_EXCEEDED')
        if n_tris == 0:
            empty = np.zeros((0, 3, 3), dtype=np.float64)
            if for_verify:
                cache[uid] = empty
            return empty
        if for_verify:
            reader.spend(n_tris)
        verts = np.empty(n_verts * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, verts)
        verts64 = verts.reshape(-1, 3).astype(np.float64)
        if not np.isfinite(mat).all():
            msg = 'Object world matrix contains non-finite values'
            raise Inconclusive(msg) if for_verify else RefusalError(msg, code='VALIDATION')
        world_verts = verts64 @ mat[:3, :3].T + mat[:3, 3]
        if not np.isfinite(world_verts).all():
            msg = 'Object vertices contain non-finite world coordinates'
            raise Inconclusive(msg) if for_verify else RefusalError(msg, code='VALIDATION')
        tri_idx = np.empty(n_tris * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get('vertices', tri_idx)
        tris = world_verts[tri_idx.reshape(-1, 3)]
        if np.linalg.det(mat[:3, :3]) < 0.0:
            tris = tris[:, ::-1]
        if for_verify:
            cache[uid] = tris
        return tris
    finally:
        if eval_obj is not None:
            eval_obj.to_mesh_clear()


def world_bounds(obj, depsgraph=None, *, require_geometry=False):
    """Accurate world-space (min_xyz, max_xyz) from evaluated geometry, never stale bound_box."""
    if obj.type == 'MESH' and obj.data is not None:
        eval_obj = None
        mesh = obj.data
        mat = None
        try:
            if _is_deformed(obj) and depsgraph is not None:
                eval_obj = obj.evaluated_get(depsgraph)
                mat = np.asarray(eval_obj.matrix_world, dtype=np.float64)
                pre_data = getattr(eval_obj, 'data', None)
                if pre_data is not None and hasattr(pre_data, 'vertices') and hasattr(pre_data, 'polygons'):
                    _check_mesh_budget(pre_data, for_verify=False)
                mesh = eval_obj.to_mesh()
            else:
                mat = np.asarray(obj.matrix_world, dtype=np.float64)
            if mesh is not None and len(mesh.vertices) > 0:
                n_verts = len(mesh.vertices)
                if n_verts > MAX_VERTICES:
                    raise RefusalError('Mesh exceeds bounded vertex limit for world bounds', code='LIMIT_EXCEEDED')
                verts = np.empty(n_verts * 3, dtype=np.float32)
                mesh_buffers.read_positions(mesh, verts)
                world = verts.reshape(-1, 3).astype(np.float64) @ mat[:3, :3].T + mat[:3, 3]
                if not np.isfinite(world).all():
                    raise RefusalError('Object vertices contain non-finite world coordinates', code='VALIDATION')
                return world.min(axis=0).tolist(), world.max(axis=0).tolist()
        finally:
            if eval_obj is not None:
                eval_obj.to_mesh_clear()
        if require_geometry:
            raise RefusalError('Target mesh has no vertices; geometric bounds are unavailable', code='VALIDATION')
    mat = np.asarray(obj.matrix_world, dtype=np.float64)
    if not np.isfinite(mat).all():
        raise RefusalError('Object world matrix contains non-finite values', code='VALIDATION')
    corners = getattr(obj, 'bound_box', None)
    if corners:
        pts = np.asarray([tuple(c) for c in corners], dtype=np.float64)
        if require_geometry and obj.type in ('MESH', 'CURVE', 'SURFACE', 'FONT', 'META') and not np.any(pts != 0.0):
            raise RefusalError('Object has empty or unavailable geometric bounds', code='VALIDATION')
        world = pts @ mat[:3, :3].T + mat[:3, 3]
        if not np.isfinite(world).all():
            raise RefusalError('Object bounding box contains non-finite world coordinates', code='VALIDATION')
        return world.min(axis=0).tolist(), world.max(axis=0).tolist()
    if require_geometry:
        raise RefusalError('Object has unavailable geometric bounds', code='VALIDATION')
    pos = mat[:3, 3].tolist()
    return list(pos), list(pos)


def _coord_of(low, high, axis_idx, mode):
    if mode == 'MIN':
        return low[axis_idx]
    if mode == 'MAX':
        return high[axis_idx]
    return 0.5 * (low[axis_idx] + high[axis_idx])


def compute_align_delta(target_min, target_max, params, ref_min=None, ref_max=None):
    """Pure world-space translation delta [dx, dy, dz] for a canonical object_align operation."""
    delta = [0.0, 0.0, 0.0]
    mode = params['mode']
    gap = float(params.get('gap', 0.0))
    if mode == 'ON':
        delta[2] = (ref_max[2] + gap) - target_min[2]
        for ax, key in ((0, 'align_x'), (1, 'align_y')):
            align = params.get(key, 'KEEP')
            if align != 'KEEP':
                delta[ax] = _coord_of(ref_min, ref_max, ax, align) - _coord_of(target_min, target_max, ax, align)
        return delta
    ax = {'X': 0, 'Y': 1, 'Z': 2}[params['axis']]
    target_val = _coord_of(target_min, target_max, ax, mode)
    if params.get('reference') is not None:
        goal = _coord_of(ref_min, ref_max, ax, params.get('reference_edge') or mode) + gap
    else:
        goal = float(params['value']) + gap
    delta[ax] = goal - target_val
    return delta


def apply_object_align(context, obj, operation):
    """Execute staged object_align using effective parent frame with post-update verification and rollback."""
    from mathutils import Vector
    from .action_budget import _update_stage
    from .action_context import _readback
    from .action_selectors import bound_epsilon

    params = operation['parameters']
    ref_obj = context.resolve(params['reference']) if params['reference'] is not None else None
    if ref_obj is not None and ref_obj == obj:
        raise RefusalError('object_align reference resolves to the target itself', code='VALIDATION')
    _update_stage(context)
    depsgraph = context.view_layer.depsgraph
    target_min, target_max = world_bounds(obj, depsgraph, require_geometry=True)
    ref_min, ref_max = world_bounds(ref_obj, depsgraph, require_geometry=True) if ref_obj is not None else (None, None)
    delta = compute_align_delta(target_min, target_max, params, ref_min, ref_max)
    delta_vec = Vector(delta)
    prev_loc = obj.location.copy()
    if obj.parent is None and not len(getattr(obj, 'constraints', ())):
        candidate_loc = prev_loc + delta_vec
    else:
        try:
            eff_parent = obj.matrix_world @ obj.matrix_basis.inverted()
            local_delta = eff_parent.to_3x3().inverted() @ delta_vec
        except ValueError as error:
            raise RefusalError('object_align cannot transform delta through a singular parent/basis frame',
                               code='VALIDATION') from error
        candidate_loc = prev_loc + local_delta
    if any(not math.isfinite(v) or abs(v) > 100000 for v in candidate_loc):
        raise RefusalError('object_align resulting location exceeds finite bounds', code='VALIDATION')
    obj.location = candidate_loc
    _update_stage(context)
    depsgraph = context.view_layer.depsgraph
    new_min, new_max = world_bounds(obj, depsgraph, require_geometry=True)
    new_ref_min, new_ref_max = (
        world_bounds(ref_obj, depsgraph, require_geometry=True) if ref_obj is not None else (None, None)
    )
    residual = compute_align_delta(new_min, new_max, params, new_ref_min, new_ref_max)
    span = max(max(new_max[i] - new_min[i] for i in range(3)), 1.0)
    coord = max(max(abs(v) for v in (*new_min, *new_max)), 1.0)
    tol = max(1e-4, bound_epsilon(span, coord) * 10.0)
    if any(abs(v) > tol for v in residual):
        obj.location = prev_loc
        _update_stage(context)
        raise RefusalError(
            'object_align could not satisfy the requested alignment (residual=%s; check parent/child cycle or '
            'constraints); staged location restored' % [round(v, 6) for v in residual],
            code='VALIDATION',
        )
    return _readback(
        obj, operation,
        location=[float(v) for v in obj.location],
        delta=[round(v, 9) for v in delta],
        world_min=[round(v, 9) for v in new_min],
        world_max=[round(v, 9) for v in new_max],
    )


def mesh_section(obj, axis='Z', coord=0.0, *, depsgraph=None):
    """Read-only exact 2D cross-section of a Blender MESH object."""
    tris = _extract_world_triangles(obj, depsgraph=depsgraph)
    return mesh_section_triangles(tris, axis=axis, coord=coord)


def mesh_clearance(obj_a, obj_b, *, depsgraph=None):
    """Read-only exact 3D surface clearance and intersection check between two Blender MESH objects."""
    tris_a = _extract_world_triangles(obj_a, depsgraph=depsgraph)
    tris_b = _extract_world_triangles(obj_b, depsgraph=depsgraph)
    return mesh_clearance_triangles(tris_a, tris_b)


def evaluate_spatial_check(reader, obj, check):
    """Budgeted, aggregate-only verification evaluator for mesh_section and mesh_clearance."""
    from .validation_reader import context_value, resolve_target

    kind = check['kind']
    depsgraph = context_value(reader.context, 'depsgraph')
    if kind == 'mesh_section':
        tris = _extract_world_triangles(obj, depsgraph=depsgraph, reader=reader)
        if len(tris) == 0:
            raise Inconclusive('mesh_section requires non-empty mesh geometry')
        try:
            raw = mesh_section_triangles(tris, axis=check['axis'], coord=check['coord'])
        except (ValueError, RuntimeError) as error:
            raise Inconclusive(str(error)) from error
        if not raw['closed']:
            raise Inconclusive('mesh_section encountered open chains; closed-loop assertions are inconclusive')
        passed = True
        if 'expected_area' in check:
            tol = check.get('tolerance')
            tol = value_tolerance(check['expected_area']) if tol is None else tol
            passed = passed and abs(raw['_raw_area'] - check['expected_area']) <= tol
        if 'expected_loops' in check:
            passed = passed and raw['loop_count'] == check['expected_loops']
        # Aggregate-only verification receipt (no raw contour coordinate arrays).
        public = {k: raw[k] for k in ('axis', 'coord', 'loop_count', 'open_chain_count', 'closed',
                                      'area', 'perimeter', 'bbox_min', 'bbox_max', 'size')}
        return passed, public

    other = resolve_target(reader.context, check['other'])
    if other is None:
        return False, {'other_exists': False}
    if other is obj:   # Two names for one object: a gap to itself is no clearance (Codex review of W-21 r2).
        raise Inconclusive('mesh_clearance measures one object against another, not against itself')
    tris_a = _extract_world_triangles(obj, depsgraph=depsgraph, reader=reader)
    tris_b = _extract_world_triangles(other, depsgraph=depsgraph, reader=reader)
    if len(tris_a) == 0 or len(tris_b) == 0:
        raise Inconclusive('mesh_clearance requires non-empty mesh geometry on both objects')
    try:
        raw = mesh_clearance_triangles(tris_a, tris_b, spend=reader.spend)
    except (ValueError, RuntimeError) as error:
        raise Inconclusive(str(error)) from error
    passed = True
    if 'min_gap' in check:
        tol = check.get('tolerance')
        tol = value_tolerance(check['min_gap']) if tol is None else tol
        passed = passed and raw['_raw_min_distance'] >= check['min_gap'] - tol
    if check.get('allow_intersecting') is False:
        passed = passed and not raw['intersecting']
    public = {k: raw[k] for k in ('min_distance', 'surface_distance', 'intersecting',
                                  'touching', 'contained', 'aabb_gap')}
    return passed, public
