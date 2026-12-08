# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-BMesh staged kernels for create_lathe and create_sweep (Blender 5.3).

All operations build geometry strictly on private staged meshes owned by
``StagedActionContext`` with pre-allocation budget checks, welded poles,
Rotation-Minimizing Bishop frames, concave-safe caps, outward normals,
auto-smooth sharp edge marking and clean UVs.
"""

import math

import bmesh
import bpy
from mathutils import Vector

from .action_boolean_invariants import bm_invariants_raw
from .action_catalog import estimated_work
from .action_context import _check_counts, _readback, _set_initial_transform
from .action_mesh_winding import repair_closed_shell_windings
from .action_parametric_checks import (
    lathe_pole_eps,
    subdivide_sweep_stations,
    validate_lathe_meridian,
    validate_sweep_path_3d,
)
from .action_parametric_math import (
    apply_miter_3d,
    build_sweep_profile,
    compute_bishop_frames,
    dedup_2d,
    eval_scale,
    offset_lathe_profile,
    profile_u_coords,
    revolve_point,
    sample_path,
    triangulate_polygon_2d,
)
from .program_names import name_created
from .refusal_codes import RefusalError

_DEFAULT_SWEEP_SHARP_DEG = 35.0


def _apply_shading(bm, smooth, angle_deg):
    """Apply flat shading or pure-BMesh smooth shading with dihedral sharp-edge marking."""
    if not smooth:
        for face in bm.faces:
            face.smooth = False
        for edge in bm.edges:
            edge.smooth = False
        return
    thresh = math.radians(angle_deg) + 1e-6
    for face in bm.faces:
        face.smooth = True
    for edge in bm.edges:
        if edge.is_manifold:
            edge.smooth = edge.calc_face_angle(0.0) <= thresh
        else:
            edge.smooth = True


def _ensure_outward_winding(bm, *, axis=None, recalc=True):
    """Guarantee nesting-aware outward outer normals and inward cavity normals on closed shells."""
    bm.normal_update()
    if not bm.faces:
        return bm_invariants_raw(bm)
    inv = bm_invariants_raw(bm)
    if inv['boundary_edges'] == 0 and inv['non_manifold_edges'] == 0:
        repair_closed_shell_windings(bm, recalc_per_component=recalc)
        bm.normal_update()
        return bm_invariants_raw(bm)
    if recalc:
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.normal_update()
        repair_closed_shell_windings(bm, recalc_per_component=False)
        inv = bm_invariants_raw(bm)
    if axis is not None and inv['boundary_edges'] > 0:
        ax_idx = {'X': 0, 'Y': 1, 'Z': 2}[axis]
        # Exact radial flux integral (n . r_vec) dA == 2 * Volume > 0 (linear integrand -> exact at tri centroids).
        radial_terms = []
        for l0, l1, l2 in bm.calc_loop_triangles():
            p0, p1, p2 = l0.vert.co, l1.vert.co, l2.vert.co
            c = (p0 + p1 + p2) / 3.0
            rad = Vector((0.0 if ax_idx == 0 else c.x, 0.0 if ax_idx == 1 else c.y, 0.0 if ax_idx == 2 else c.z))
            radial_terms.append(float(0.5 * (p1 - p0).cross(p2 - p0).dot(rad)))
        abs_flux = math.fsum(abs(t) for t in radial_terms)
        if abs_flux > 0.0 and math.fsum(radial_terms) < -1e-12 * abs_flux:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
            bm.normal_update()
            inv = bm_invariants_raw(bm)
    return inv


def _local_dimensions(bm, scale):
    if not bm.verts:
        return [0.0, 0.0, 0.0]
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    return [
        round((max(xs) - min(xs)) * abs(scale[0]), 6),
        round((max(ys) - min(ys)) * abs(scale[1]), 6),
        round((max(zs) - min(zs)) * abs(scale[2]), 6),
    ]


def _check_finite(bm, label):
    if any(not math.isfinite(val) or abs(val) > 100000 for v in bm.verts for val in v.co):
        raise RefusalError(f'{label} generated nonfinite or unbounded coordinates', code='VALIDATION')


def _require_face(bm, verts, label, uv_layer=None, uvs=None):
    if len(verts) < 3 or len(set(verts)) != len(verts):
        raise RefusalError(f'{label} encountered degenerate duplicate vertices in face construction', code='VALIDATION')
    try:
        face = bm.faces.new(verts)
    except ValueError as err:
        raise RefusalError(f'{label} failed to construct manifold face: {err}', code='VALIDATION') from err
    if uv_layer is not None and uvs is not None:
        for loop, uv in zip(face.loops, uvs):
            loop[uv_layer].uv = uv
    return face


def _scaled_volume_readback(inv, scale):
    if not (inv['watertight'] and inv['finite_volume'] and math.isfinite(inv['signed_volume'])):
        return None
    vol = inv['signed_volume'] * abs(float(scale[0]) * float(scale[1]) * float(scale[2]))
    return round(vol, 9) if abs(vol) >= 1e-6 else vol


def _curve_v_coords(pts, closed):
    m = len(pts)
    acc = [0.0]
    segs = m if closed else (m - 1)
    for j in range(segs):
        p0, p1 = pts[j], pts[(j + 1) % m]
        acc.append(acc[-1] + math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
    total = acc[-1]
    if total <= 1e-12:
        return [j / max(segs, 1) for j in range(segs + 1)]
    return [c / total for c in acc]


def _cap_lathe_cut_planes(bm, poly_2d, start_verts, end_verts, uv_layer):
    """Triangulate and cap the start (theta=0) and end (theta=angle) partial-arc cut planes."""
    pts, svs, evs = [], [], []
    for p, sv, ev in zip(poly_2d, start_verts, end_verts):
        if not pts or (sv != svs[-1] and math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1e-7):
            pts.append(p)
            svs.append(sv)
            evs.append(ev)
    if len(pts) >= 2 and (svs[0] == svs[-1] or math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-7):
        pts.pop()
        svs.pop()
        evs.pop()
    if len(pts) < 3:
        raise RefusalError('create_lathe partial-arc cut plane collapsed to fewer than 3 vertices', code='VALIDATION')
    try:
        tris = triangulate_polygon_2d(pts)
    except ValueError as err:
        raise RefusalError(f'create_lathe partial-arc cap failed: {err}', code='VALIDATION') from err
    rs = [p[0] for p in pts]
    hs = [p[1] for p in pts]
    r_lo, r_span = min(rs), max(max(rs) - min(rs), 1e-6)
    h_lo, h_span = min(hs), max(max(hs) - min(hs), 1e-6)
    cap_uvs = [((p[0] - r_lo) / r_span, (p[1] - h_lo) / h_span) for p in pts]
    for ia, ib, ic in tris:
        _require_face(bm, (svs[ia], svs[ib], svs[ic]), 'create_lathe', uv_layer, (cap_uvs[ia], cap_uvs[ib], cap_uvs[ic]))
        _require_face(bm, (evs[ia], evs[ic], evs[ib]), 'create_lathe', uv_layer, (cap_uvs[ia], cap_uvs[ic], cap_uvs[ib]))


def apply_create_lathe(context, operation):
    """Execute staged create_lathe with pole welding, hollow vessel offset and cylindrical UVs."""
    params = operation['parameters']
    work = estimated_work(operation)
    _check_counts(work['vertices'], work['edges'], work['faces'])

    segs = params['segments']
    angle = params['angle']
    axis = params['axis']
    thickness = params['thickness']
    is_full = abs(angle - 2.0 * math.pi) <= 1e-5
    n_slices = segs if is_full else (segs + 1)
    pole_eps = lathe_pole_eps(params['profile'])

    if thickness > 0.0:
        try:
            curves, closed_loop = offset_lathe_profile(params['profile'], thickness)
        except ValueError as err:
            raise RefusalError(str(err), code='VALIDATION') from err
    else:
        closed_loop = params['closed_profile']
        pts = dedup_2d(params['profile'], closed=closed_loop)
        pts = dedup_2d([(0.0 if r <= pole_eps else r, h) for r, h in pts], closed=closed_loop)
        if not closed_loop and params['cap_ends']:
            if pts[0][0] > pole_eps:
                pts = [(0.0, pts[0][1])] + pts
            if pts[-1][0] > pole_eps:
                pts = pts + [(0.0, pts[-1][1])]
        curves = [pts]
        try:
            validate_lathe_meridian(curves, closed_loop, pole_eps, require_solid=bool(closed_loop or params['cap_ends']))
        except ValueError as err:
            raise RefusalError(str(err), code='VALIDATION') from err

    expect_solid = (
        (is_full and (params['closed_profile'] or thickness > 0.0 or params['cap_ends']))
        or (not is_full and params['cap_ends'])
    )
    mesh = context.track_id(bpy.data.meshes.new(params['name'] + ' Mesh'))
    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.new('UVMap') if params['generate_uv'] else None
        all_poly_2d, all_start_v, all_end_v = [], [], []

        for curve_pts in curves:
            m = len(curve_pts)
            v_coords = _curve_v_coords(curve_pts, closed_loop)
            grid = []
            for r, h in curve_pts:
                if r <= pole_eps:
                    pole = bm.verts.new(revolve_point(0.0, h, 0.0, axis))
                    grid.append([pole] * n_slices)
                else:
                    ring = [bm.verts.new(revolve_point(r, h, angle * i / segs, axis)) for i in range(n_slices)]
                    grid.append(ring)

            seg_count = m if closed_loop else (m - 1)
            for i in range(segs):
                i_next = ((i + 1) % segs) if is_full else (i + 1)
                u0, u1 = i / segs, (i + 1) / segs
                u_mid = 0.5 * (u0 + u1)
                for j in range(seg_count):
                    j_next = (j + 1) % m
                    a0, a1 = grid[j][i], grid[j][i_next]
                    b0, b1 = grid[j_next][i], grid[j_next][i_next]
                    v0, v1 = v_coords[j], v_coords[j + 1]
                    if a0 == a1 and b0 == b1:
                        continue
                    if a0 == a1:
                        _require_face(bm, (a0, b1, b0), 'create_lathe', uv_layer, ((u_mid, v0), (u1, v1), (u0, v1)))
                    elif b0 == b1:
                        _require_face(bm, (a0, a1, b0), 'create_lathe', uv_layer, ((u0, v0), (u1, v0), (u_mid, v1)))
                    else:
                        _require_face(bm, (a0, a1, b1, b0), 'create_lathe', uv_layer,
                                      ((u0, v0), (u1, v0), (u1, v1), (u0, v1)))

            if not is_full:
                all_poly_2d.extend(curve_pts)
                all_start_v.extend(row[0] for row in grid)
                all_end_v.extend(row[segs] for row in grid)

        if not is_full and params['cap_ends'] and all_poly_2d:
            _cap_lathe_cut_planes(bm, all_poly_2d, all_start_v, all_end_v, uv_layer)

        # Clean up any unused interior axis-run pole vertices after optional cut-plane capping.
        orphan_poles = [v for v in bm.verts if not v.link_faces and not v.link_edges]
        if orphan_poles:
            bmesh.ops.delete(bm, geom=orphan_poles, context='VERTS')

        if not bm.faces:
            raise RefusalError('create_lathe produced no faces from the given profile', code='VALIDATION')

        # Preserve meridian's relative inner/outer wall winding on uncapped partial arcs.
        inv = _ensure_outward_winding(bm, axis=axis, recalc=is_full or params['cap_ends'])
        if expect_solid and (not inv['watertight'] or not inv['finite_volume'] or inv['signed_volume'] <= 0.0):
            raise RefusalError('create_lathe failed to produce a watertight positive-volume solid', code='VALIDATION')
        _apply_shading(bm, params['smooth'], params['smooth_angle_deg'])
        _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))
        _check_finite(bm, 'create_lathe')
        dims = _local_dimensions(bm, params['scale'])
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()

    obj = context.track_id(bpy.data.objects.new(params['name'], mesh))
    _set_initial_transform(obj, params)
    context.add_object(obj, params['alias'])
    alias = ('$' + params['alias']) if params['alias'] else None
    name = name_created(context, obj, params['name'], alias, bpy.data.objects.get)
    return _readback(
        obj, operation,
        object=name,
        created=True,
        alias=alias,
        is_manifold=bool(inv['watertight']),
        volume=_scaled_volume_readback(inv, params['scale']),
        dimensions=dims,
        uv_map='UVMap' if params['generate_uv'] else None,
    )


def _place_sweep_ring(bm, loop_2d, origin, u_vec, v_vec, miter, scale_val, twist_angle):
    """Emit one 3D cross-section ring at ``origin`` in rotated, mitered Bishop frame."""
    if abs(twist_angle) > 1e-9:
        ct, st = math.cos(twist_angle), math.sin(twist_angle)
        ru = (u_vec[0] * ct + v_vec[0] * st, u_vec[1] * ct + v_vec[1] * st, u_vec[2] * ct + v_vec[2] * st)
        rv = (-u_vec[0] * st + v_vec[0] * ct, -u_vec[1] * st + v_vec[1] * ct, -u_vec[2] * st + v_vec[2] * ct)
    else:
        ru, rv = u_vec, v_vec
    ring = []
    ox, oy, oz = origin
    for pu, pv in loop_2d:
        su, sv = pu * scale_val, pv * scale_val
        off = (su * ru[0] + sv * rv[0], su * ru[1] + sv * rv[1], su * ru[2] + sv * rv[2])
        moff = apply_miter_3d(off, miter)
        ring.append(bm.verts.new((ox + moff[0], oy + moff[1], oz + moff[2])))
    return ring


def _check_sweep_strips(path_pts, rings, closed_path):
    """Refuse adjacent mitered rings that cross or fold backward along any path span."""
    n = len(path_pts)
    n_spans = n if closed_path else (n - 1)
    for i in range(n_spans):
        i_next = (i + 1) % n
        seg = Vector(path_pts[i_next]) - Vector(path_pts[i])
        seg_len = seg.length
        if seg_len <= 1e-6:
            raise RefusalError('create_sweep span collapsed to zero length', code='VALIDATION')
        seg_dir = seg / seg_len
        r0, r1 = rings[i], rings[i_next]
        for v0, v1 in zip(r0, r1):
            if (v1.co - v0.co).dot(seg_dir) <= 1e-7 * seg_len:
                raise RefusalError(
                    'create_sweep profile width exceeds path corner or segment clearance, causing a self-folding strip',
                    code='VALIDATION',
                )


def _cap_sweep_polygon(bm, loop_2d, start_ring, end_ring, uv_layer):
    """Watertight concave-safe triangulation caps at start (-T) and end (+T) of a swept solid."""
    try:
        tris = triangulate_polygon_2d(loop_2d)
    except ValueError as err:
        raise RefusalError(f'create_sweep cap triangulation failed: {err}', code='VALIDATION') from err
    us = [p[0] for p in loop_2d]
    vs = [p[1] for p in loop_2d]
    u_lo, u_span = min(us), max(max(us) - min(us), 1e-6)
    v_lo, v_span = min(vs), max(max(vs) - min(vs), 1e-6)
    cap_uvs = [((p[0] - u_lo) / u_span, (p[1] - v_lo) / v_span) for p in loop_2d]
    for ia, ib, ic in tris:
        _require_face(bm, (start_ring[ia], start_ring[ic], start_ring[ib]), 'create_sweep', uv_layer,
                      (cap_uvs[ia], cap_uvs[ic], cap_uvs[ib]))
        _require_face(bm, (end_ring[ia], end_ring[ib], end_ring[ic]), 'create_sweep', uv_layer,
                      (cap_uvs[ia], cap_uvs[ib], cap_uvs[ic]))


def apply_create_sweep(context, operation):
    """Execute staged create_sweep with Rotation-Minimizing Bishop frames and clamped miters."""
    params = operation['parameters']
    work = estimated_work(operation)
    _check_counts(work['vertices'], work['edges'], work['faces'])

    closed_path = params['closed_path']
    path_pts = sample_path(params['path'], params['interpolation'], params['path_subdivisions'], closed_path)
    path_pts = subdivide_sweep_stations(path_pts, closed=closed_path, twist=params['twist'], scale_curve=params['scale_curve'])
    try:
        validate_sweep_path_3d(path_pts, closed=closed_path)
    except ValueError as err:
        raise RefusalError(str(err), code='VALIDATION') from err
    outer_loop, inner_loop = build_sweep_profile(params)
    _, us, vs, arc_params, miters = compute_bishop_frames(path_pts, closed=closed_path)

    n_stations = len(path_pts)
    n_spans = n_stations if closed_path else (n_stations - 1)
    p_verts = len(outer_loop) + (len(inner_loop) if inner_loop is not None else 0)
    _check_counts(n_stations * p_verts, (n_stations + n_spans) * p_verts, n_spans * p_verts)
    u_outer = profile_u_coords(outer_loop)
    u_inner = profile_u_coords(inner_loop) if inner_loop is not None else None
    expect_solid = closed_path or params['cap_ends']

    mesh = context.track_id(bpy.data.meshes.new(params['name'] + ' Mesh'))
    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.new('UVMap') if params['generate_uv'] else None
        outer_rings, inner_rings = [], []
        for i in range(n_stations):
            s = arc_params[i]
            sc = eval_scale(s, params['scale_start'], params['scale_end'], params['scale_curve'])
            tw = params['twist'] * s
            outer_rings.append(_place_sweep_ring(bm, outer_loop, path_pts[i], us[i], vs[i], miters[i], sc, tw))
            if inner_loop is not None:
                inner_rings.append(_place_sweep_ring(bm, inner_loop, path_pts[i], us[i], vs[i], miters[i], sc, tw))

        _check_sweep_strips(path_pts, outer_rings, closed_path)
        if inner_loop is not None:
            _check_sweep_strips(path_pts, inner_rings, closed_path)

        m_out = len(outer_loop)
        for i in range(n_spans):
            i_next = (i + 1) % n_stations
            v0 = arc_params[i]
            v1 = 1.0 if (closed_path and i == n_spans - 1) else arc_params[i_next]
            r0, r1 = outer_rings[i], outer_rings[i_next]
            for j in range(m_out):
                jn = (j + 1) % m_out
                u0, u1 = u_outer[j], u_outer[j + 1]
                _require_face(bm, (r0[j], r0[jn], r1[jn], r1[j]), 'create_sweep', uv_layer,
                              ((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
            if inner_loop is not None:
                ir0, ir1 = inner_rings[i], inner_rings[i_next]
                m_in = len(inner_loop)
                for j in range(m_in):
                    jn = (j + 1) % m_in
                    u0, u1 = u_inner[j], u_inner[j + 1]
                    _require_face(bm, (ir0[jn], ir0[j], ir1[j], ir1[jn]), 'create_sweep', uv_layer,
                                  ((u1, v0), (u0, v0), (u0, v1), (u1, v1)))

        if not closed_path and params['cap_ends']:
            if inner_loop is not None:
                o0, oe = outer_rings[0], outer_rings[-1]
                i0, ie = inner_rings[0], inner_rings[-1]
                m_r = len(outer_loop)
                for j in range(m_r):
                    jn = (j + 1) % m_r
                    u0, u1 = u_outer[j], u_outer[j + 1]
                    _require_face(bm, (o0[jn], o0[j], i0[j], i0[jn]), 'create_sweep', uv_layer,
                                  ((u1, 0.0), (u0, 0.0), (u0, 1.0), (u1, 1.0)))
                    _require_face(bm, (oe[j], oe[jn], ie[jn], ie[j]), 'create_sweep', uv_layer,
                                  ((u0, 0.0), (u1, 0.0), (u1, 1.0), (u0, 1.0)))
            else:
                _cap_sweep_polygon(bm, outer_loop, outer_rings[0], outer_rings[-1], uv_layer)

        if not bm.faces:
            raise RefusalError('create_sweep produced no faces', code='VALIDATION')

        inv = _ensure_outward_winding(bm, recalc=False)
        if expect_solid and (not inv['watertight'] or not inv['finite_volume'] or inv['signed_volume'] <= 0.0):
            raise RefusalError('create_sweep failed to produce a watertight positive-volume solid', code='VALIDATION')
        _apply_shading(bm, params['smooth'], _DEFAULT_SWEEP_SHARP_DEG)
        _check_counts(len(bm.verts), len(bm.edges), len(bm.faces))
        _check_finite(bm, 'create_sweep')
        dims = _local_dimensions(bm, params['scale'])
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()

    obj = context.track_id(bpy.data.objects.new(params['name'], mesh))
    _set_initial_transform(obj, params)
    context.add_object(obj, params['alias'])
    alias = ('$' + params['alias']) if params['alias'] else None
    name = name_created(context, obj, params['name'], alias, bpy.data.objects.get)
    return _readback(
        obj, operation,
        object=name,
        created=True,
        alias=alias,
        is_manifold=bool(inv['watertight']),
        volume=_scaled_volume_readback(inv, params['scale']),
        dimensions=dims,
        uv_map='UVMap' if params['generate_uv'] else None,
        path_samples=n_stations,
        profile_verts=len(outer_loop) + (len(inner_loop) if inner_loop is not None else 0),
    )
