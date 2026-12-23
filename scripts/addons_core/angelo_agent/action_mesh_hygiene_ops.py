# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-BMesh staged kernels for mesh_cleanup and mesh_bridge_fill (Blender 5.3).

All topology edits execute strictly in memory on private staged mesh copies
owned by ``StagedActionContext`` with ZERO Edit Mode switches, ZERO external
asset dependencies, exact budget guards, nesting-aware cavity winding and full
Undo/rollback safety.
"""

import math

import bmesh
from mathutils import Vector

from .action_boolean_invariants import bm_invariants_raw
from .action_budget import _modifier_bound
from .action_context import _check_counts, _mesh, _readback
from . import v330_selector_handles as _sel_h
from .action_mesh_loops import (
    auto_pair_boundary_loops,
    check_bridge_alignment_budget,
    trace_closed_edge_loops,
)
from .action_mesh_winding import delete_internal_cap_faces, internal_cap_faces, repair_closed_shell_windings
from .refusal_codes import RefusalError

_SYMMETRIZE_DIR = {
    'NEG_X_TO_POS_X': '-X', 'POS_X_TO_NEG_X': 'X',
    'NEG_Y_TO_POS_Y': '-Y', 'POS_Y_TO_NEG_Y': 'Y',
    'NEG_Z_TO_POS_Z': '-Z', 'POS_Z_TO_NEG_Z': 'Z',
}
_AXIS_IDX = {'X': 0, 'Y': 1, 'Z': 2}
_DEFAULT_DIST = 0.0001


def _bmesh_op(label, fn, *args, **kwargs):
    """Run a BMesh operator and map native RuntimeError/ValueError to coded VALIDATION refusal."""
    try:
        return fn(*args, **kwargs)
    except RefusalError:
        raise
    except (RuntimeError, ValueError) as err:
        raise RefusalError(f'{label}: {err}', code='VALIDATION') from err


def _mesh_diag(bm):
    if not bm.verts:
        return 0.0
    xs, ys, zs = [v.co.x for v in bm.verts], [v.co.y for v in bm.verts], [v.co.z for v in bm.verts]
    return math.sqrt((max(xs) - min(xs)) ** 2 + (max(ys) - min(ys)) ** 2 + (max(zs) - min(zs)) ** 2)


def _default_dist(diag):
    """Scale down omitted default tolerances when the mesh-local bounding diagonal is under 1.0 unit."""
    if diag > 0.0 and diag < 1.0:
        return min(_DEFAULT_DIST, max(1e-7, 1e-5 * diag))
    return _DEFAULT_DIST


def _delete_loose_elements(bm):
    """Remove edges with no incident faces and vertices with no incident edges/faces."""
    v_before, e_before = len(bm.verts), len(bm.edges)
    loose_edges = [e for e in bm.edges if not e.link_faces]
    if loose_edges:
        _bmesh_op('mesh_cleanup delete_loose', bmesh.ops.delete, bm, geom=loose_edges, context='EDGES')
    loose_verts = [v for v in bm.verts if not v.link_faces and not v.link_edges]
    if loose_verts:
        _bmesh_op('mesh_cleanup delete_loose', bmesh.ops.delete, bm, geom=loose_verts, context='VERTS')
    return max(0, v_before - len(bm.verts)), max(0, e_before - len(bm.edges))


def _check_finite(bm, label):
    if any(not math.isfinite(val) or abs(val) > 100000 for v in bm.verts for val in v.co):
        raise RefusalError(f'{label} generated nonfinite or unbounded coordinates', code='VALIDATION')


def _unique_modifier_name(obj, base='Angelo Weighted Normal'):
    if obj.modifiers.get(base) is None:
        return base
    for i in range(1, 32):
        cand = f'{base}.{i:03d}'
        if obj.modifiers.get(cand) is None:
            return cand
    raise RefusalError('Unable to allocate unique WEIGHTED_NORMAL modifier name', code='VALIDATION')


def _scaled_signed_volume(inv, obj):
    if not (inv['watertight'] and inv['finite_volume'] and math.isfinite(inv['signed_volume'])):
        return None
    det_scale = abs(float(obj.scale[0]) * float(obj.scale[1]) * float(obj.scale[2]))
    vol = inv['signed_volume'] * det_scale
    return round(vol, 9) if abs(vol) >= 1e-6 else vol


def _symmetrize_bm(bm, sym_mode, merge_distance, diag):
    """Budget plane-crossing splits, strip coplanar cap walls on the plane, and run bmesh.ops.symmetrize."""
    ax = _AXIS_IDX[sym_mode[-1]]
    keep_sign = 1.0 if sym_mode.startswith('POS_') else -1.0
    # Separate symmetry-plane tolerance from merge_distance so merge_distance=0 never breaks the seam.
    sym_dist = max(float(merge_distance) if merge_distance is not None else 0.0, max(1e-6, 1e-6 * diag))

    # Strip internal coplanar cap patches lying strictly on the symmetry plane (preserve exterior flanges).
    if bm.faces and all(keep_sign * v.co[ax] >= -sym_dist for v in bm.verts):
        if any(abs(v.co[ax]) > sym_dist for v in bm.verts):
            plane_faces = [f for f in bm.faces if all(abs(v.co[ax]) <= sym_dist for v in f.verts)]
            cap_faces = list(internal_cap_faces(plane_faces))
            if cap_faces and len(cap_faces) < len(bm.faces):
                _bmesh_op('mesh_cleanup symmetrize', delete_internal_cap_faces, bm, cap_faces)

    n_cross = sum(
        1 for e in bm.edges
        if (e.verts[0].co[ax] > sym_dist and e.verts[1].co[ax] < -sym_dist)
        or (e.verts[0].co[ax] < -sym_dist and e.verts[1].co[ax] > sym_dist)
    )
    _check_counts(
        len(bm.verts) * 2 + n_cross * 2,
        len(bm.edges) * 2 + n_cross * 3,
        len(bm.faces) * 2 + n_cross,
    )
    geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
    _bmesh_op('mesh_cleanup symmetrize', bmesh.ops.symmetrize, bm,
              input=geom, direction=_SYMMETRIZE_DIR[sym_mode], dist=sym_dist)
    _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))


def apply_mesh_cleanup(context, obj, operation):
    """Execute whole-mesh pure-BMesh hygiene, cavity-safe winding repair, symmetrize and auto-smooth."""
    mesh = _mesh(context, obj, topology=True)
    params = operation['parameters']
    existing_wn = next((m for m in obj.modifiers if m.type == 'WEIGHTED_NORMAL'), None)
    if params['add_weighted_normal'] and existing_wn is None and len(obj.modifiers) >= 16:
        raise RefusalError('mesh_cleanup add_weighted_normal exceeds the 16-modifier limit', code='VALIDATION')

    merged_verts = removed_loose_verts = removed_loose_edges = 0
    dissolved_degenerate = flipped_faces = sharp_edges_marked = 0
    was_inward_wound = False
    weighted_mod_name = None
    created_wn = False
    had_custom_normals = mesh.attributes.get('custom_normal') is not None
    custom_normals_cleared = False

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        had_faces = len(bm.faces) > 0
        diag = _mesh_diag(bm)

        merge_dist = params['merge_distance'] if 'merge_distance' in params else _default_dist(diag)
        do_delete_loose = bool(params['delete_loose']) if 'delete_loose' in params else had_faces
        deg_dist = float(params['degenerate_dist']) if 'degenerate_dist' in params else _default_dist(diag)

        if merge_dist is not None and len(bm.verts) > 0:
            v_before = len(bm.verts)
            _bmesh_op('mesh_cleanup remove_doubles', bmesh.ops.remove_doubles,
                      bm, verts=list(bm.verts), dist=float(merge_dist))
            merged_verts = max(0, v_before - len(bm.verts))

        if do_delete_loose:
            rv, re_ = _delete_loose_elements(bm)
            removed_loose_verts += rv
            removed_loose_edges += re_

        if params['dissolve_degenerate'] and len(bm.edges) > 0:
            f_before = len(bm.faces)
            e_before = len(bm.edges)
            _bmesh_op('mesh_cleanup dissolve_degenerate', bmesh.ops.dissolve_degenerate,
                      bm, dist=deg_dist, edges=list(bm.edges))
            dissolved_degenerate = max(0, f_before - len(bm.faces))
            if dissolved_degenerate == 0:
                dissolved_degenerate = max(0, e_before - len(bm.edges))
            if do_delete_loose:
                rv, re_ = _delete_loose_elements(bm)
                removed_loose_verts += rv
                removed_loose_edges += re_

        if params['symmetrize'] is not None and len(bm.verts) > 0:
            _symmetrize_bm(bm, params['symmetrize'], merge_dist, diag)

        if had_faces and len(bm.faces) == 0:
            raise RefusalError(
                'mesh_cleanup removed all faces from a non-empty mesh; reduce merge_distance or degenerate_dist',
                code='VALIDATION',
            )

        if params['recalculate_normals'] and len(bm.faces) > 0:
            bm.normal_update()
            before_normals = {f: f.normal.copy() for f in bm.faces}
            _, was_inward_wound = _bmesh_op(
                'mesh_cleanup recalculate_normals',
                repair_closed_shell_windings,
                bm, recalc_per_component=True, return_inward=True,
            )
            bm.normal_update()
            flipped_faces = sum(1 for f in bm.faces if f in before_normals and f.normal.dot(before_normals[f]) < -1e-6)

        shade_mode = params['shade_mode']
        if shade_mode == 'SMOOTH':
            for face in bm.faces:
                face.smooth = True
        elif shade_mode == 'FLAT':
            for face in bm.faces:
                face.smooth = False
        elif shade_mode == 'AUTO_SMOOTH':
            bm.normal_update()
            thresh = math.radians(params['smooth_angle_deg']) + 1e-6
            for face in bm.faces:
                face.smooth = True
            for edge in bm.edges:
                if edge.is_manifold and edge.calc_face_angle(0.0) > thresh:
                    edge.smooth = False
                    sharp_edges_marked += 1

        _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))
        _check_finite(bm, 'mesh_cleanup')
        inv = bm_invariants_raw(bm)

        if params['add_weighted_normal']:
            if existing_wn is not None:
                existing_wn.keep_sharp = True
                weighted_mod_name = existing_wn.name
            else:
                weighted_mod_name = _unique_modifier_name(obj)
                mod = obj.modifiers.new(weighted_mod_name, 'WEIGHTED_NORMAL')
                mod.keep_sharp = True
                created_wn = True

        _modifier_bound(
            context, obj,
            shape_override={'vertices': len(bm.verts), 'edges': len(bm.edges), 'faces': len(bm.faces)},
            prospective=created_wn,
        )
        bm.to_mesh(mesh)
        topo_changed = params['symmetrize'] is not None or merged_verts > 0 or dissolved_degenerate > 0
        should_clear_custom = params['clear_custom_normals'] or (
            had_custom_normals and (topo_changed or flipped_faces > 0 or shade_mode != 'KEEP')
        )
        if should_clear_custom:
            attr = mesh.attributes.get('custom_normal')
            if attr is not None:
                mesh.attributes.remove(attr)
                custom_normals_cleared = True
        mesh.update()
        context.topology_versions[obj] = context.topology_versions.get(obj, 0) + 1
    finally:
        bm.free()

    extra = {
        'merged_verts': merged_verts, 'removed_loose_verts': removed_loose_verts,
        'removed_loose_edges': removed_loose_edges, 'dissolved_degenerate': dissolved_degenerate,
        'flipped_faces': flipped_faces, 'was_inward_wound': was_inward_wound,
        'sharp_edges_marked': sharp_edges_marked, 'is_manifold': bool(inv['watertight']),
        'non_manifold_edges': inv['non_manifold_edges'], 'signed_volume': _scaled_signed_volume(inv, obj),
        'custom_normals_cleared': custom_normals_cleared,
        'topology_step': context.topology_versions[obj],
    }
    if weighted_mod_name is not None:
        extra['weighted_normal_modifier'] = weighted_mod_name
    return _readback(obj, operation, **extra)


def _bridge_loops_op(bm, params, ctx_info):
    has_explicit, target_edges = _sel_h.select_bridge_edges(*ctx_info, bm, params)
    if has_explicit:
        loops = trace_closed_edge_loops(
            target_edges, require_full_coverage=True, require_boundary=True, label='BRIDGE_LOOPS',
        )
        if len(loops) != 2:
            raise RefusalError(
                f'BRIDGE_LOOPS explicit selection must form exactly 2 disjoint open edge loops (found {len(loops)})',
                code='VALIDATION',
            )
        loop_a, loop_b = loops[0][0], loops[1][0]
        check_bridge_alignment_budget(loop_a, loop_b)
        c_a = sum((v.co for v in loops[0][1]), Vector((0.0, 0.0, 0.0))) / len(loops[0][1])
        c_b = sum((v.co for v in loops[1][1]), Vector((0.0, 0.0, 0.0))) / len(loops[1][1])
    elif params['auto_boundary_loops']:
        loop_a, loop_b, c_a, c_b = auto_pair_boundary_loops(bm)
    else:
        raise RefusalError('BRIDGE_LOOPS requires edge_indices, edge_selector, or auto_boundary_loops=True', code='VALIDATION')

    target_edges = loop_a + loop_b
    sum_loop = len(loop_a) + len(loop_b)
    _check_counts(len(bm.verts), len(bm.edges) + sum_loop * 2, len(bm.faces) + sum_loop)

    f_before = len(bm.faces)
    res = _bmesh_op(
        'BRIDGE_LOOPS', bmesh.ops.bridge_loops, bm,
        edges=target_edges, use_pairs=False, use_cyclic=False, twist_offset=params['twist_offset'],
    )
    if not res['faces']:
        raise RefusalError('BRIDGE_LOOPS produced no faces; verify selected edges form 2 valid loops', code='VALIDATION')

    cuts = params['cuts']
    span_edges = res['edges']
    if cuts > 0 and span_edges:
        n_span = len(span_edges)
        n_bridge_faces = len(res['faces'])
        _check_counts(
            len(bm.verts) + n_span * cuts,
            len(bm.edges) + n_span * cuts + n_bridge_faces * cuts,
            len(bm.faces) + n_bridge_faces * cuts,
        )
        mean_span = sum(e.calc_length() for e in span_edges) / n_span
        sub = _bmesh_op(
            'BRIDGE_LOOPS subdivide', bmesh.ops.subdivide_edges, bm,
            edges=span_edges, cuts=cuts, smooth=params['smoothness'],
            smooth_falloff='SMOOTH', use_grid_fill=True,
        )
        pf = params['profile_factor']
        if abs(pf) > 1e-6 and mean_span > 1e-7:
            bm.normal_update()
            inner_verts = [el for el in sub['geom_inner'] if isinstance(el, bmesh.types.BMVert)]
            axis_vec = c_b - c_a
            axis_len2 = axis_vec.length_squared
            for v in inner_verts:
                t = max(0.0, min(1.0, (v.co - c_a).dot(axis_vec) / axis_len2)) if axis_len2 > 1e-12 else 0.5
                v.co += v.normal * (pf * math.sin(math.pi * t) * mean_span * 0.25)
    return max(0, len(bm.faces) - f_before)


def _grid_fill_op(bm, params, ctx_info):
    has_explicit, target_edges = _sel_h.select_bridge_edges(*ctx_info, bm, params)
    if has_explicit:
        pass
    elif params['auto_boundary_loops']:
        target_edges = [e for e in bm.edges if e.is_boundary or len(e.link_faces) == 0]
        if not target_edges:
            raise RefusalError('GRID_FILL found no open boundary loops on the target mesh', code='VALIDATION')
    else:
        raise RefusalError('GRID_FILL requires edge_indices, edge_selector, or auto_boundary_loops=True', code='VALIDATION')

    loops = trace_closed_edge_loops(
        target_edges, require_full_coverage=has_explicit, require_boundary=True, label='GRID_FILL',
    )
    if not loops:
        raise RefusalError('GRID_FILL requires at least one closed edge loop', code='VALIDATION')
    f_before = len(bm.faces)
    for loop_edges, _loop_verts in loops:
        n = len(loop_edges)
        if n < 4 or n % 2 != 0:
            raise RefusalError(
                f'GRID_FILL requires even closed boundary loops of >= 4 edges (found {n}); use CAP_HOLES for odd loops',
                code='VALIDATION',
            )
        span = params['span'] if params['span'] is not None else max(1, n // 4)
        if not 1 <= span <= (n // 2) - 1:
            raise RefusalError(f'GRID_FILL span={span} is invalid for a {n}-edge loop (allowed 1..{n // 2 - 1})', code='VALIDATION')
        cross = (n - 2 * span) // 2
        _check_counts(
            len(bm.verts) + (span - 1) * (cross - 1),
            len(bm.edges) + 2 * span * cross + span + cross,
            len(bm.faces) + span * cross,
        )
        shift = params['offset'] % n
        ordered = loop_edges[shift:] + loop_edges[:shift]
        rails = ordered[0:span] + ordered[span + cross:2 * span + cross]
        loop_edge_set = set(loop_edges)
        res = _bmesh_op('GRID_FILL', bmesh.ops.grid_fill, bm, edges=rails, use_smooth=False, use_interp_simple=False)
        new_faces = set(res['faces'])
        if not new_faces:
            raise RefusalError(f'GRID_FILL could not fill the {n}-edge loop with span={span}', code='VALIDATION')
        # Verify grid_fill stayed strictly confined to the validated opening.
        edge_counts = {}
        for face in new_faces:
            for edge in face.edges:
                edge_counts[edge] = edge_counts.get(edge, 0) + 1
        patch_boundary = {e for e, cnt in edge_counts.items() if cnt == 1}
        if patch_boundary != loop_edge_set or len(new_faces) != span * cross:
            raise RefusalError(
                'GRID_FILL rail discovery escaped the requested boundary loop; select an isolated even boundary cycle',
                code='VALIDATION',
            )
    return max(0, len(bm.faces) - f_before)


def _cap_holes_op(bm, params, ctx_info):
    has_explicit, target_edges = _sel_h.select_bridge_edges(*ctx_info, bm, params)
    if has_explicit:
        pass
    elif params['auto_boundary_loops']:
        target_edges = [e for e in bm.edges if e.is_boundary]
        if not target_edges:
            return 0
    else:
        raise RefusalError('CAP_HOLES requires edge_indices, edge_selector, or auto_boundary_loops=True', code='VALIDATION')
    candidate_loops = trace_closed_edge_loops(
        target_edges, require_full_coverage=False, require_boundary=False, label='CAP_HOLES',
    )
    _check_counts(len(bm.verts), len(bm.edges), len(bm.faces) + max(1, len(candidate_loops)))
    f_before = len(bm.faces)
    _bmesh_op('CAP_HOLES', bmesh.ops.holes_fill, bm, edges=target_edges, sides=params['max_hole_sides'])
    created = max(0, len(bm.faces) - f_before)
    if created == 0 and has_explicit:
        raise RefusalError(
            'CAP_HOLES filled 0 holes for the selected edges (no open boundary loop within max_hole_sides)',
            code='VALIDATION',
        )
    return created


def _solidify_shell_op(bm, params, ctx_info):
    faces = _sel_h.select_bridge_faces(*ctx_info, bm, params)
    if not faces:
        raise RefusalError('SOLIDIFY_SHELL requires at least one face', code='VALIDATION')
    face_set = set(faces)
    sel_verts = {v for f in faces for v in f.verts}
    sel_edges = {e for f in faces for e in f.edges}
    rim_edges = sum(1 for e in sel_edges if sum(1 for f in e.link_faces if f in face_set) == 1)
    _check_counts(len(bm.verts) + len(sel_verts), len(bm.edges) + len(sel_edges) + rim_edges, len(bm.faces) + len(faces) + rim_edges)
    f_before = len(bm.faces)
    _bmesh_op('SOLIDIFY_SHELL', bmesh.ops.solidify, bm, geom=faces, thickness=params['thickness'])
    return max(0, len(bm.faces) - f_before)


def _poke_op(bm, params, ctx_info):
    faces = _sel_h.select_bridge_faces(*ctx_info, bm, params)
    if not faces:
        raise RefusalError('POKE requires at least one face', code='VALIDATION')
    add_v = len(faces)
    add_e = sum(len(f.verts) for f in faces)
    add_f = sum(max(0, len(f.verts) - 1) for f in faces)
    _check_counts(len(bm.verts) + add_v, len(bm.edges) + add_e, len(bm.faces) + add_f)
    res = _bmesh_op('POKE', bmesh.ops.poke, bm, faces=faces, offset=0.0)
    return len(res['faces'])


def apply_mesh_bridge_fill(context, obj, operation):
    """Execute pure-BMesh BRIDGE_LOOPS, GRID_FILL, CAP_HOLES, SOLIDIFY_SHELL or POKE."""
    mesh = _mesh(context, obj, topology=True)
    params = operation['parameters']
    op = params['operation']
    had_custom_normals = mesh.attributes.get('custom_normal') is not None

    ctx_info, handles = (context, obj, mesh), None
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        for seq in (bm.verts, bm.edges, bm.faces):
            seq.ensure_lookup_table()
        bm.normal_update()
        out_snap = _sel_h.snapshot_bm(bm, params) if params.get('out') is not None else None
        if op == 'BRIDGE_LOOPS':
            created_faces = _bridge_loops_op(bm, params, ctx_info)
        elif op == 'GRID_FILL':
            created_faces = _grid_fill_op(bm, params, ctx_info)
        elif op == 'CAP_HOLES':
            created_faces = _cap_holes_op(bm, params, ctx_info)
        elif op == 'SOLIDIFY_SHELL':
            created_faces = _solidify_shell_op(bm, params, ctx_info)
        else:
            created_faces = _poke_op(bm, params, ctx_info)

        # Automatic no-op CAP_HOLES must not rewrite mesh normals, bump topology_step,
        # or record a mesh write that would swap the live datablock / break linked sharing.
        if op == 'CAP_HOLES' and created_faces == 0:
            inv = bm_invariants_raw(bm)
            if out_snap is not None:
                handles = _sel_h.capture_bridge_fill(context, obj, bm, out_snap)
            return _readback(
                obj, operation, bridge_operation=op, created_faces=0, remaining_boundary_edges=inv['boundary_edges'],
                is_manifold=bool(inv['watertight']), topology_step=context.topology_versions.get(obj, 0),
                target_read_only=True, **({'result_handles': handles} if handles else {}),
            )

        if params['recalculate_normals'] and len(bm.faces) > 0:
            # Preserve solidify's consistent outer/inner winding; repair nesting signs for all ops.
            _bmesh_op('mesh_bridge_fill recalculate_normals', repair_closed_shell_windings,
                      bm, recalc_per_component=(op != 'SOLIDIFY_SHELL'))

        _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))
        _check_finite(bm, 'mesh_bridge_fill')
        inv = bm_invariants_raw(bm)
        _modifier_bound(context, obj, shape_override={'vertices': len(bm.verts), 'edges': len(bm.edges), 'faces': len(bm.faces)})
        bm.to_mesh(mesh)
        if had_custom_normals:
            attr = mesh.attributes.get('custom_normal')
            if attr is not None:
                mesh.attributes.remove(attr)
        mesh.update()
        context.topology_versions[obj] = context.topology_versions.get(obj, 0) + 1
        if out_snap is not None:
            handles = _sel_h.capture_bridge_fill(context, obj, bm, out_snap)
    finally:
        bm.free()

    return _readback(
        obj, operation, bridge_operation=op, created_faces=created_faces, remaining_boundary_edges=inv['boundary_edges'],
        is_manifold=bool(inv['watertight']), topology_step=context.topology_versions[obj],
        **({'result_handles': handles} if handles else {}),
    )
