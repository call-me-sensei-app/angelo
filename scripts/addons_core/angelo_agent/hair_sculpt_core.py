# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender geometry kernels for Angelo's Stylized Hair Toolkit."""

import json
import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.geometry import interpolate_bezier

from . import (
    hair_sculpt_collision as hcol,
    hair_sculpt_extrude as extrude,
    hair_sculpt_lock_math as hlock,
    hair_sculpt_math as hmath,
    hair_sculpt_panels as panels,
)
from .anime_char_common import LANDMARK_PROP
from .hair_sculpt_spec import GUIDE_TAG, LAYER_TAG, WALL_META_PROP, WALL_TAG
from .refusal_codes import RefusalError


def _track(datablock, track_id=None):
    return track_id(datablock) if callable(track_id) else datablock


def _head_vg_indices(head_obj, n_verts, full_body):
    preferred = [vg.index for vg in head_obj.vertex_groups if vg.name in ('angelo_scalp', 'angelo_face')]
    if not preferred and full_body:
        preferred = [vg.index for vg in head_obj.vertex_groups
                     if 'head' in vg.name.lower() or 'scalp' in vg.name.lower()]
    if not preferred:
        return None
    vset = set(preferred)
    picked = [v.index for v in head_obj.data.vertices
              if v.index < n_verts and any(g.group in vset and g.weight > 0.2 for g in v.groups)]
    return picked if len(picked) >= 4 else None


def estimate_head_frame(head_obj, depsgraph=None):
    """Estimate local head center, radii and height from landmarks, head VGs, or evaluated bounds."""
    if head_obj is None or head_obj.type != 'MESH' or head_obj.data is None:
        raise RefusalError('Head/scalp reference must be a MESH object', code='VALIDATION')
    base_mesh = head_obj.data
    if not len(base_mesh.vertices):
        raise RefusalError(f'Head/scalp mesh {head_obj.name!r} has no vertices', code='VALIDATION')

    lm = None
    raw = head_obj.get(LANDMARK_PROP)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            hc = Vector(parsed['head_center'])
            radii = [max(float(v), 1e-3) for v in parsed.get('head_radii', [0.10, 0.11, 0.12])]
            head_h = max(float(parsed.get('head_height', radii[2] * 2.0)), 1e-3)
            eye_z = float(parsed.get('eye_l', [0.0, 0.0, hc.z - 0.08 * radii[2]])[2])
            lm = {'center': hc, 'radii': radii, 'head_height': head_h, 'eye_z': eye_z}
        except (ValueError, KeyError, TypeError):
            lm = None
    if lm is not None and depsgraph is None:
        return lm

    eval_obj = head_obj.evaluated_get(depsgraph) if depsgraph is not None else head_obj
    mesh = eval_obj.to_mesh() if depsgraph is not None else base_mesh
    try:
        n_v = len(mesh.vertices)
        if not n_v:
            return lm or {'center': Vector((0, 0, 0)), 'radii': [0.1, 0.1, 0.1], 'head_height': 0.2, 'eye_z': -0.01}
        same_topo = (n_v == len(base_mesh.vertices))
        if lm is not None:
            if not same_topo:
                return lm
            hc, rr = lm['center'], lm['radii']
            idxs = [i for i, v in enumerate(base_mesh.vertices)
                    if ((v.co.x - hc.x) / rr[0]) ** 2 + ((v.co.y - hc.y) / rr[1]) ** 2
                    + ((v.co.z - hc.z) / rr[2]) ** 2 <= 1.7]
            if len(idxs) < 4:
                return lm
            coords = [mesh.vertices[i].co.copy() for i in idxs]
        else:
            all_co = [v.co.copy() for v in mesh.vertices]
            lo0 = [min(c[a] for c in all_co) for a in range(3)]
            hi0 = [max(c[a] for c in all_co) for a in range(3)]
            full_body = (hi0[2] - lo0[2]) > 2.0 * max(hi0[0] - lo0[0], hi0[1] - lo0[1], 1e-4)
            idxs = _head_vg_indices(head_obj, n_v, full_body) if same_topo else None
            coords = [all_co[i] for i in idxs] if idxs else all_co
            if not idxs and not full_body:
                coords = hcol.trim_neck_coords(coords)
        lo = [min(c[a] for c in coords) for a in range(3)]
        hi = [max(c[a] for c in coords) for a in range(3)]
        center = Vector((0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1]), 0.5 * (lo[2] + hi[2])))
        radii = [max(0.5 * (hi[a] - lo[a]), 1e-3) for a in range(3)]
        return {'center': center, 'radii': radii, 'head_height': radii[2] * 2.0, 'eye_z': center.z - 0.08 * radii[2]}
    finally:
        if depsgraph is not None:
            eval_obj.to_mesh_clear()


def head_world_frame(head_obj, depsgraph=None):
    """World-space ``(center, radii)`` of ``head_obj``'s head ellipsoid (evaluated when ``depsgraph`` is provided)."""
    if head_obj is None or head_obj.type != 'MESH' or head_obj.data is None or not len(head_obj.data.vertices):
        return None
    frame = estimate_head_frame(head_obj, depsgraph=depsgraph)
    eval_obj = head_obj.evaluated_get(depsgraph) if depsgraph is not None else head_obj
    mw = eval_obj.matrix_world
    wc = mw @ frame['center']
    m3 = mw.to_3x3()
    radii = tuple(max(float(frame['radii'][i]) * max(m3.col[i].length, 1e-5), 0.01) for i in range(3))
    return {'center': (float(wc.x), float(wc.y), float(wc.z)), 'radii': radii}


def head_world_center(head_obj, depsgraph=None):
    """World-space center of ``head_obj``'s head ellipsoid (evaluated when ``depsgraph`` is provided)."""
    wf = head_world_frame(head_obj, depsgraph=depsgraph)
    return wf['center'] if wf is not None else None


def build_world_bvh(obj, depsgraph=None):
    """Build an outward-oriented world-space ``BVHTree`` for ``obj`` (evaluated if ``depsgraph`` is provided)."""
    if obj is None or obj.type != 'MESH' or obj.data is None:
        raise RefusalError('Scalp BVH requires a MESH object', code='VALIDATION')
    return hcol.build_combined_world_bvh([obj], depsgraph=depsgraph)


build_multi_world_bvh = hcol.build_combined_world_bvh
project_points_to_bvh = hcol.project_points_to_bvh


def enforce_mesh_bvh_clearance(bm, bvh, clearance_m, ref_center=None, *, root_exempt_v=0.0, ring_groups=None):
    """Push clipped bmesh vertices/rings outside ``bvh`` with optional root exemption & rigid-ring shifts."""
    hcol.enforce_mesh_bvh_clearance_ex(
        bm, bvh, clearance_m, ref_center=ref_center, root_exempt_v=root_exempt_v, ring_groups=ring_groups,
    )


def _bezier_auto_handles(coords, cyclic=False):
    """Compute smooth Catmull-Rom Bezier left/right handles for a sequence of Vector coords."""
    n = len(coords)
    handles = []
    for i, co in enumerate(coords):
        if n == 1:
            handles.append((co.copy(), co.copy()))
            continue
        prev_co = coords[(i - 1) % n] if (cyclic or i > 0) else (co * 2.0 - coords[1])
        next_co = coords[(i + 1) % n] if (cyclic or i < n - 1) else (co * 2.0 - coords[n - 2])
        tang = (next_co - prev_co) * (1.0 / 6.0)
        handles.append((co - tang, co + tang))
    return handles


def sample_curve_world(curve_obj, samples_v=16):
    """Sample a Blender CURVE object's first spline into world-space 3D tuples."""
    if curve_obj is None or curve_obj.type != 'CURVE' or curve_obj.data is None:
        raise RefusalError('Expected a CURVE object for stylized hair guide sampling', code='VALIDATION')
    if not len(curve_obj.data.splines):
        raise RefusalError(f'Curve {curve_obj.name!r} has no splines', code='VALIDATION')
    spline = curve_obj.data.splines[0]
    mw = curve_obj.matrix_world
    raw_pts = []
    if spline.type == 'BEZIER':
        bps = list(spline.bezier_points)
        if len(bps) < 2:
            raise RefusalError(f'Curve {curve_obj.name!r} needs at least 2 points', code='VALIDATION')
        res = max(4, int(getattr(spline, 'resolution_u', 12) or 12))
        coords = [bp.co.copy() for bp in bps]
        # Curves authored via Python data API often leave AUTO handles at (0,0,0) until Edit Mode.
        uninit = all(
            bp.handle_left.length < 1e-7 and bp.handle_right.length < 1e-7
            for bp in bps if bp.co.length > 1e-4
        )
        auto_h = _bezier_auto_handles(coords, cyclic=bool(spline.use_cyclic_u)) if uninit else None
        seg_count = len(bps) if spline.use_cyclic_u else (len(bps) - 1)
        for i in range(seg_count):
            ni = (i + 1) % len(bps)
            a, b = bps[i], bps[ni]
            h_right = auto_h[i][1] if auto_h is not None else a.handle_right
            h_left = auto_h[ni][0] if auto_h is not None else b.handle_left
            seg = interpolate_bezier(a.co, h_right, h_left, b.co, res + 1)
            for k, pt in enumerate(seg):
                if i > 0 and k == 0:
                    continue
                wp = mw @ pt
                raw_pts.append((float(wp.x), float(wp.y), float(wp.z)))
    elif spline.type == 'NURBS':
        pts = list(spline.points)
        if len(pts) < 2:
            raise RefusalError(f'Curve {curve_obj.name!r} needs at least 2 points', code='VALIDATION')
        coords = [(float(pt.co[0]), float(pt.co[1]), float(pt.co[2])) for pt in pts]
        weights = [float(pt.co[3]) if len(pt.co) >= 4 else float(getattr(pt, 'weight', 1.0)) for pt in pts]
        try:
            eval_local = hmath.evaluate_nurbs_spline(
                coords, weights, order_u=int(getattr(spline, 'order_u', 4) or 4),
                cyclic=bool(spline.use_cyclic_u), endpoint=bool(getattr(spline, 'use_endpoint_u', True)),
                resolution_u=max(4, int(getattr(spline, 'resolution_u', 12) or 12)),
            )
        except ValueError as err:
            raise RefusalError(str(err), code='VALIDATION') from None
        raw_pts = [tuple(float(c) for c in (mw @ Vector(p))) for p in eval_local]
    else:
        pts = list(spline.points)
        if len(pts) < 2:
            raise RefusalError(f'Curve {curve_obj.name!r} needs at least 2 points', code='VALIDATION')
        for pt in pts:
            wp = mw @ Vector((pt.co[0], pt.co[1], pt.co[2]))
            raw_pts.append((float(wp.x), float(wp.y), float(wp.z)))

    try:
        return hmath.resample_polyline(raw_pts, max(2, int(samples_v)), cyclic=bool(spline.use_cyclic_u))
    except ValueError as err:
        raise RefusalError(str(err), code='VALIDATION') from None


def create_guide_curve(
    name, points_world, *, cyclic=False, weld_curves=(), weld_radius=0.015,
    scalp_bvh=None, clearance_m=0.0025, ref_center=None, snap_to_scalp=False, track_id=None,
):
    """Create a 3D Bezier/Poly hair guide CURVE datablock + object with weld & scalp clearance."""
    pts, snaps = hmath.weld_curve_points(points_world, weld_curves, weld_radius=weld_radius)
    if scalp_bvh is not None:
        if len(pts) < 12:
            try:
                pts = hmath.resample_polyline(pts, 12, cyclic=bool(cyclic))
            except ValueError:
                pass
        pts = project_points_to_bvh(
            pts, scalp_bvh, clearance_m=clearance_m, ref_center=ref_center, snap_to_surface=snap_to_scalp,
        )
    if len(pts) < 2:
        raise RefusalError('Hair guide curve requires at least 2 points', code='VALIDATION')

    curve = _track(bpy.data.curves.new(name, 'CURVE'), track_id)
    curve.dimensions = '3D'
    curve.resolution_u = 12
    spline = curve.splines.new('BEZIER')
    spline.bezier_points.add(len(pts) - 1)
    coords = [Vector(co) for co in pts]
    auto_h = _bezier_auto_handles(coords, cyclic=bool(cyclic))
    for bp, co, (hl, hr) in zip(spline.bezier_points, coords, auto_h):
        if scalp_bvh is not None:
            hl = Vector(project_points_to_bvh([tuple(hl)], scalp_bvh, clearance_m=clearance_m, ref_center=ref_center)[0])
            hr = Vector(project_points_to_bvh([tuple(hr)], scalp_bvh, clearance_m=clearance_m, ref_center=ref_center)[0])
        bp.co = co
        bp.handle_left = hl
        bp.handle_right = hr
        bp.handle_left_type = 'FREE'
        bp.handle_right_type = 'FREE'
    spline.use_cyclic_u = bool(cyclic)

    obj = _track(bpy.data.objects.new(name, curve), track_id)
    obj[GUIDE_TAG] = True
    return obj, snaps


def _populate_mesh_from_quads(
    mesh, verts, faces, face_uvs, *, bvh=None, clearance_m=0.0, ref_center=None, root_exempt_v=0.0, ring_groups=None,
):
    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.new('UVMap')
        bverts = [bm.verts.new(co) for co in verts]
        bm.verts.ensure_lookup_table()
        for f_ids, uvs in zip(faces, face_uvs):
            try:
                f = bm.faces.new(tuple(bverts[i] for i in f_ids))
            except ValueError:
                continue
            for lp, uv in zip(f.loops, uvs):
                lp[uv_layer].uv = uv
        if bvh is not None and clearance_m > 0.0:
            enforce_mesh_bvh_clearance(
                bm, bvh, clearance_m, ref_center=ref_center, root_exempt_v=root_exempt_v, ring_groups=ring_groups,
            )
        bm.normal_update()
        # Split shading normals along sharp cap/edge creases (> 64 deg) so walls stay crisp & 8-sided braids smooth!
        sharp_cos = math.cos(math.radians(64.0))
        for e in bm.edges:
            if len(e.link_faces) == 2:
                e.smooth = (e.link_faces[0].normal.dot(e.link_faces[1].normal) >= sharp_cos)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.shade_smooth()


# ---------------------------------------------------------------------------
# Drawing Panels (delegated to hair_sculpt_panels to keep modules bounded)
# ---------------------------------------------------------------------------

def build_panel_object(
    name, preset, head_obj=None, *, side='BOTH', clearance_mm=6.0, width=0.22,
    length=0.26, arch=0.22, segments_u=8, segments_v=10, track_id=None, head_name=None, depsgraph=None,
):
    """Create a 3D floating Drawing Panel mesh object anchored to ``head_obj`` (or standalone)."""
    return panels.build_panel_object(
        name, preset, head_obj=head_obj,
        estimate_head_frame_fn=estimate_head_frame,
        populate_mesh_fn=_populate_mesh_from_quads,
        build_world_bvh_fn=build_world_bvh,
        project_points_fn=project_points_to_bvh,
        side=side, clearance_mm=clearance_mm, width=width, length=length,
        arch=arch, segments_u=segments_u, segments_v=segments_v, track_id=track_id,
        head_name=head_name, depsgraph=depsgraph,
    )


# ---------------------------------------------------------------------------
# F: Bridge Curves to Wall & E: Extrude Wall Thickness & Braids
# ---------------------------------------------------------------------------

def _curve_min_max_sep(curve, existing_curves):
    if not existing_curves:
        return float('inf')
    return min(max(min(hmath.v_dist(p, q) for q in other) for p in curve) for other in existing_curves)


def build_wall_object(
    name, curves_world, *, samples_v=14, cyclic_u=False, auto_order=True,
    weld_radius=0.015, scalp_bvh=None, clearance_m=0.0025, extrude_thickness=0.0,
    profile='DIAMOND', root_taper=0.72, tip_taper=0.09, ref_center=None, track_id=None,
    tip_collapse=False, tip_collapse_start=0.65, preserve_drawn_width=False, compact_profile=False,
    close_top_pole=False, single_spine_width=0.0, roll_deg=0.0, arch_ratio=0.10,
    root_exempt_v=0.0, rigid_ring_clearance=False, crown_normal_mix=0.0, crown_normal_radii=None,
    layer_name=None, custom_profile=None, profile_mid=None, profile_tip=None,
    extras=(), split_end_v=0.0, split_spread=0.028, loop_guide_zs=(), flush_root_taper=False, preserve_v_spacing=False,
):
    """Bridge 2+ curves (or 1 spine with width/extras/split_end_v) into a stylized hair wall."""
    src_curves = list(curves_world)
    artist_data = None
    if src_curves and not cyclic_u:
        try:
            artist_data = hlock.build_artist_lock_data(
                src_curves, samples_v=samples_v, extrude_thickness=extrude_thickness, profile=profile,
                root_taper=root_taper, tip_taper=tip_taper, tip_collapse=tip_collapse,
                tip_collapse_start=tip_collapse_start, compact_profile=compact_profile,
                single_spine_width=single_spine_width, roll_deg=roll_deg, custom_profile=custom_profile,
                profile_mid=profile_mid, profile_tip=profile_tip, extras=extras,
                split_end_v=split_end_v, split_spread=split_spread, loop_guide_zs=loop_guide_zs,
                ref_center=ref_center,
            )
        except ValueError as err:
            raise RefusalError(str(err), code='VALIDATION') from None

    total_snaps = 0
    if artist_data is not None:
        data = artist_data
        wall = data
        thickened = True
    else:
        if len(src_curves) == 1 and float(single_spine_width) > 1e-6 and not cyclic_u:
            try:
                spine = hmath.resample_polyline(src_curves[0], max(4, int(samples_v)), cyclic=False)
                src_curves = hlock.build_single_spine_rails(
                    spine, float(single_spine_width), n_u=(3 if compact_profile else 5),
                    root_scale=root_taper, tip_scale=tip_taper, arch_ratio=arch_ratio,
                    roll_deg=roll_deg, ref_center=ref_center,
                )
                auto_order, weld_radius = False, 0.0
            except ValueError as err:
                raise RefusalError(str(err), code='VALIDATION') from None
        elif len(src_curves) < 2:
            raise RefusalError('Hair wall requires at least 2 guide curves', code='VALIDATION')

        welded_curves = []
        for curve in src_curves:
            raw_curve = [(float(p[0]), float(p[1]), float(p[2])) for p in curve]
            if loop_guide_zs:
                from . import hair_sculpt_branch_math as hbranch
                raw_curve = hbranch.resample_with_loop_guides(raw_curve, loop_guide_zs, samples_v=samples_v)
            pts, snaps = hmath.weld_curve_points(raw_curve, welded_curves, weld_radius=weld_radius)
            if welded_curves and snaps:
                pre_sep = _curve_min_max_sep(raw_curve, welded_curves)
                post_sep = _curve_min_max_sep(pts, welded_curves)
                if pre_sep > 1e-4 and post_sep < max(1e-4, 0.25 * pre_sep):
                    pts, snaps = raw_curve, []
            total_snaps += len(snaps)
            if scalp_bvh is not None and clearance_m > 0.0 and float(root_exempt_v) <= 1e-5:
                pts = project_points_to_bvh(pts, scalp_bvh, clearance_m=clearance_m, ref_center=ref_center)
            welded_curves.append(pts)
        try:
            wall = hmath.build_quad_wall_data(
                welded_curves, samples_v=samples_v, cyclic_u=cyclic_u, ref_center=ref_center, auto_order=auto_order,
                preserve_v_spacing=preserve_v_spacing,
            )
            thickened = float(extrude_thickness) > 1e-6
            use_enhanced = any((tip_collapse, preserve_drawn_width, compact_profile, close_top_pole, rigid_ring_clearance, flush_root_taper))
            if thickened and use_enhanced:
                data = hlock.extrude_wall_enhanced(
                    wall['verts'], wall['n_u'], wall['n_v'], thickness=extrude_thickness,
                    profile=profile, root_taper=root_taper, tip_taper=tip_taper,
                    cyclic_u=cyclic_u, ref_center=ref_center, tip_collapse=tip_collapse,
                    tip_collapse_start=tip_collapse_start, preserve_drawn_width=preserve_drawn_width,
                    compact_profile=compact_profile, close_top_pole=close_top_pole, flush_root_taper=flush_root_taper,
                )
            elif thickened:
                data = hmath.extrude_wall_data(
                    wall['verts'], wall['n_u'], wall['n_v'], thickness=extrude_thickness,
                    profile=profile, root_taper=root_taper, tip_taper=tip_taper,
                    cyclic_u=cyclic_u, ref_center=ref_center,
                )
            else:
                data = wall
        except ValueError as err:
            raise RefusalError(str(err), code='VALIDATION') from None

    mesh = _track(bpy.data.meshes.new(name), track_id)
    rings = data.get('ring_groups') if rigid_ring_clearance else None
    _populate_mesh_from_quads(
        mesh, data['verts'], data['faces'], data['face_uvs'],
        bvh=scalp_bvh, clearance_m=clearance_m, ref_center=ref_center,
        root_exempt_v=root_exempt_v, ring_groups=rings,
    )
    crown_normals_applied = False
    if float(crown_normal_mix) > 1e-4 and ref_center is not None:
        crown_normals_applied = hcol.apply_crown_dome_normals(
            mesh, ref_center, radii=crown_normal_radii or (0.11, 0.12, 0.12), mix_factor=crown_normal_mix,
        )
    obj = _track(bpy.data.objects.new(name, mesh), track_id)
    obj[WALL_TAG] = True
    meta = {
        'n_u': int(data['n_u']), 'n_v': int(data['n_v']), 'cyclic_u': bool(cyclic_u), 'thickened': thickened,
        'profile': profile if thickened else 'SHEET', 'tip_collapsed': bool(data.get('tip_collapsed', False)),
    }
    if layer_name:
        obj[LAYER_TAG] = str(layer_name)
        meta['layer'] = str(layer_name)
    obj[WALL_META_PROP] = json.dumps(meta, sort_keys=True)
    res = {
        'n_u': int(data['n_u']), 'n_v': int(data['n_v']), 'thickened': thickened, 'snaps': total_snaps,
        'tip_collapsed': bool(data.get('tip_collapsed', False)), 'crown_normals': crown_normals_applied,
        'verts': len(mesh.vertices), 'faces': len(mesh.polygons),
    }
    if layer_name:
        res['layer_name'] = str(layer_name)
    return obj, res


def plan_extrude_wall_object(wall_obj, **kw):
    """Validate & precompute E (Extrude Wall Thickness) for ``wall_obj`` without mutating it."""
    return extrude.plan_extrude_wall_object(wall_obj, enforce_clearance_fn=enforce_mesh_bvh_clearance, **kw)


def discard_extrude_wall_plans(plans):
    extrude.discard_extrude_wall_plans(plans)


def commit_extrude_wall_plan(plan):
    """Apply a pre-validated wall thickening plan atomically."""
    return extrude.commit_extrude_wall_plan(
        plan, populate_mesh_fn=_populate_mesh_from_quads, enforce_clearance_fn=enforce_mesh_bvh_clearance,
    )


def extrude_wall_object(wall_obj, **kw):
    """Apply E (Extrude Wall Thickness) to ``wall_obj`` in place with smooth normals & V-UVs."""
    return commit_extrude_wall_plan(plan_extrude_wall_object(wall_obj, **kw))


def build_braid_object(
    name, spine_world, *, link_count=14, strands=3, width=0.055, thickness=0.030,
    twist_deg=0.0, weave_tightness=0.85, root_taper=0.85, tip_taper=0.14,
    profile='OVAL', scalp_bvh=None, clearance_m=0.002, ref_center=None, track_id=None,
):
    """Build a continuous interwoven all-quad braid mesh along ``spine_world``."""
    pts = list(spine_world)
    if scalp_bvh is not None and clearance_m > 0.0:
        # Clear and smooth the braid spine with full cross-section margin BEFORE sweeping so links never flatten!
        spine_margin = clearance_m + 0.56 * max(0.5 * float(width), float(thickness))
        if len(pts) < 16:
            try:
                pts = hmath.resample_polyline(pts, 16, cyclic=False)
            except ValueError:
                pass
        for _ in range(4):
            pts = project_points_to_bvh(pts, scalp_bvh, clearance_m=spine_margin, ref_center=ref_center)
            if len(pts) >= 3:
                pts = [pts[0]] + [hmath.v_lerp(pts[i], hmath.v_lerp(pts[i - 1], pts[i + 1], 0.5), 0.35)
                                  for i in range(1, len(pts) - 1)] + [pts[-1]]
        pts = project_points_to_bvh(pts, scalp_bvh, clearance_m=spine_margin, ref_center=ref_center)
    try:
        braid = hmath.build_braid_link_data(
            pts, link_count=link_count, strands=strands, width=width, thickness=thickness,
            twist_deg=twist_deg, weave_tightness=weave_tightness,
            root_taper=root_taper, tip_taper=tip_taper, profile=profile, ref_center=ref_center,
        )
    except ValueError as err:
        raise RefusalError(str(err), code='VALIDATION') from None

    mesh = _track(bpy.data.meshes.new(name), track_id)
    _populate_mesh_from_quads(
        mesh, braid['verts'], braid['faces'], braid['face_uvs'],
        bvh=scalp_bvh, clearance_m=clearance_m, ref_center=ref_center,
    )
    obj = _track(bpy.data.objects.new(name, mesh), track_id)
    obj[WALL_TAG] = True
    return obj, {
        'link_count': int(braid['link_count']), 'strands': int(braid['strands']),
        'profile': profile, 'verts': len(mesh.vertices), 'faces': len(mesh.polygons),
    }
