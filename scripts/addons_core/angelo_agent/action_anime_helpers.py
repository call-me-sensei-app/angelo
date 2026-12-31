# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Geometry & proxy helpers for Wave 2.5 anime production kernels."""

import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from . import mesh_transform
from .refusal_codes import RefusalError


def unique_object_name(context, desired):
    """Allocate a clean non-colliding staged object name for internal helper objects."""
    candidate = desired[:64]
    if bpy.data.objects.get(candidate) is None and candidate not in context.collection.objects:
        return candidate
    for idx in range(1, 999):
        suffix = f'.{idx:03d}'
        trial = candidate[: 64 - len(suffix)] + suffix
        if bpy.data.objects.get(trial) is None and trial not in context.collection.objects:
            return trial
    return candidate


def vertex_group_weights(mesh, vg_index):
    weights = [0.0] * len(mesh.vertices)
    for idx, vert in enumerate(mesh.vertices):
        for group in vert.groups:
            if group.group == vg_index:
                weights[idx] = float(group.weight)
                break
    return weights


def fit_ellipsoid(mesh, weights, center_param, radii_param):
    if weights is not None:
        coords = [v.co for idx, v in enumerate(mesh.vertices) if weights[idx] > 1e-5]
        if not coords:
            coords = [v.co for v in mesh.vertices]
    else:
        coords = [v.co for v in mesh.vertices]
    if not coords:
        raise RefusalError('anime_face_normals requires a mesh with at least one vertex', code='VALIDATION')
    lo = [min(c[a] for c in coords) for a in range(3)]
    hi = [max(c[a] for c in coords) for a in range(3)]
    center = list(center_param) if center_param is not None else [0.5 * (lo[a] + hi[a]) for a in range(3)]
    radii = (list(radii_param) if radii_param is not None
             else [max(0.5 * (hi[a] - lo[a]), 1e-3) for a in range(3)])
    return center, radii


def ellipsoid_normal(co, center, radii):
    dx = (co.x - center[0]) / max(radii[0] * radii[0], 1e-12)
    dy = (co.y - center[1]) / max(radii[1] * radii[1], 1e-12)
    dz = (co.z - center[2]) / max(radii[2] * radii[2], 1e-12)
    vec = Vector((dx, dy, dz))
    return vec.normalized() if vec.length > 1e-8 else Vector((0.0, -1.0, 0.0))


def populate_proxy_mesh(proxy_mesh, center, radii):
    """Build or overwrite a smooth 24x16 ellipsoid proxy mesh in place."""
    bm = bmesh.new()
    try:
        bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=16, radius=1.0)
        scale_mat = Matrix.Translation(Vector(center)) @ Matrix.Diagonal((radii[0], radii[1], radii[2], 1.0))
        mesh_transform.bake(bm, scale_mat)
        bm.to_mesh(proxy_mesh)
    finally:
        bm.free()
    proxy_mesh.shade_smooth()


def proxy_matches_ellipsoid(proxy_obj, center, radii, tol=1e-4):
    """Return True if an existing mesh proxy already matches ``(center, radii)`` in local space."""
    if proxy_obj is None or proxy_obj.type != 'MESH' or proxy_obj.data is None or not len(proxy_obj.data.vertices):
        return False
    coords = [v.co for v in proxy_obj.data.vertices]
    lo = [min(c[a] for c in coords) for a in range(3)]
    hi = [max(c[a] for c in coords) for a in range(3)]
    cur_center = [0.5 * (lo[a] + hi[a]) for a in range(3)]
    cur_radii = [0.5 * (hi[a] - lo[a]) for a in range(3)]
    return (all(abs(cur_center[a] - center[a]) <= tol for a in range(3))
            and all(abs(cur_radii[a] - radii[a]) <= tol for a in range(3)))


def hair_profile_2d(profile, width, thickness):
    hw, ht = 0.5 * width, 0.5 * thickness
    if profile == 'DIAMOND':
        return [(-hw, 0.0), (0.0, ht), (hw, 0.0), (0.0, -ht)], [(0, 1, 2, 3)]
    if profile == 'FLAT_RIBBON':
        return [(-hw, ht), (hw, ht), (hw, -ht), (-hw, -ht)], [(0, 1, 2, 3)]
    if profile == 'CRESCENT':
        pts = [
            (-hw, -0.15 * ht), (0.0, ht), (hw, -0.15 * ht),
            (0.65 * hw, -0.75 * ht), (0.0, 0.15 * ht), (-0.65 * hw, -0.75 * ht),
        ]
        return pts, [(0, 1, 4, 5), (1, 2, 3, 4)]
    pts = [(hw * math.cos(2.0 * math.pi * k / 8.0), ht * math.sin(2.0 * math.pi * k / 8.0)) for k in range(8)]
    return pts, [(0, 1, 2, 7), (2, 3, 6, 7), (3, 4, 5, 6)]


def hair_spine_and_scale(params):
    segs = int(params['segments'])
    length = float(params['length'])
    arch = float(params['arch'])
    taper_tip = max(float(params['taper_tip']), 0.005)
    spine, scales = [], []
    for i in range(segs + 1):
        t = i / segs
        y = -arch * length * math.sin(math.pi * t)
        z = -length * t
        spine.append(Vector((0.0, y, z)))
        if t < 0.22:
            env = 0.78 + 0.22 * math.sin((t / 0.22) * (0.5 * math.pi))
        else:
            u = (t - 0.22) / 0.78
            env = taper_tip + (1.0 - taper_tip) * (0.5 * (1.0 + math.cos(math.pi * u)))
        scales.append(max(env, 0.005))
    return spine, scales


def build_hair_mesh(context, params, spine, scales):
    segs = len(spine) - 1
    pts_2d, cap_quads = hair_profile_2d(params['profile'], float(params['width']), float(params['thickness']))
    n_ring = len(pts_2d)
    mesh = context.track_id(bpy.data.meshes.new(params['name']))
    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.new('UVMap')
        rings = []
        x_axis = Vector((1.0, 0.0, 0.0))
        for i, pos in enumerate(spine):
            if i == 0:
                tangent = (spine[1] - spine[0]).normalized()
            elif i == segs:
                tangent = (spine[segs] - spine[segs - 1]).normalized()
            else:
                tangent = (spine[i + 1] - spine[i - 1]).normalized()
            out_axis = tangent.cross(x_axis)
            out_axis = out_axis.normalized() if out_axis.length > 1e-8 else Vector((0.0, -1.0, 0.0))
            s = scales[i]
            ring = [bm.verts.new(pos + x_axis * (px * s) + out_axis * (py * s)) for px, py in pts_2d]
            rings.append(ring)
        for i in range(segs):
            v0, v1 = i / segs, (i + 1) / segs
            for k in range(n_ring):
                kn = (k + 1) % n_ring
                u0, u1 = k / n_ring, (k + 1) / n_ring
                face = bm.faces.new((rings[i][k], rings[i][kn], rings[i + 1][kn], rings[i + 1][k]))
                for loop, uv in zip(face.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                    loop[uv_layer].uv = uv
        for quad in cap_quads:
            f_root = bm.faces.new(tuple(rings[0][k] for k in reversed(quad)))
            for loop in f_root.loops:
                loop[uv_layer].uv = (0.5, 0.0)
            f_tip = bm.faces.new(tuple(rings[segs][k] for k in quad))
            for loop in f_tip.loops:
                loop[uv_layer].uv = (0.5, 1.0)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.shade_smooth()
    return mesh


def build_hair_curve(context, params, spine, scales):
    """Build an editable 3D NURBS curve honoring width, thickness and facet profile."""
    curve = context.track_id(bpy.data.curves.new(params['name'], 'CURVE'))
    curve.dimensions = '3D'
    curve.resolution_u = 12
    width = float(params['width'])
    thickness = float(params['thickness'])
    profile = params['profile']
    curve.bevel_mode = 'ROUND'
    curve.bevel_depth = 0.5 * min(width, thickness)
    curve.extrude = max(0.0, 0.5 * (width - thickness))
    curve.bevel_resolution = 0 if profile in ('DIAMOND', 'FLAT_RIBBON') else 2
    curve.use_fill_caps = True
    spline = curve.splines.new('NURBS')
    spline.points.add(len(spine) - 1)
    for pt, pos, s in zip(spline.points, spine, scales):
        pt.co = (pos.x, pos.y, pos.z, 1.0)
        pt.radius = s
    spline.use_endpoint_u = True
    spline.order_u = min(3, len(spine))
    return curve


def build_smooth_rim_facing(tree, x, y, by_id):
    """Build Cycles smooth-rim Facing/Normal sockets reading CORNER ``angelo_smooth_normal`` with fallback."""
    geom = tree.nodes.new('ShaderNodeNewGeometry')
    geom.location = (x - 860, y - 40)
    attr = tree.nodes.new('ShaderNodeAttribute')
    attr.name = attr.label = 'CyclesSmoothRimAttr'
    attr.attribute_name = 'angelo_smooth_normal'
    attr.location = (x - 860, y + 120)
    vt = tree.nodes.new('ShaderNodeVectorTransform')
    vt.vector_type, vt.convert_from, vt.convert_to = 'NORMAL', 'OBJECT', 'WORLD'
    vt.location = (x - 680, y + 120)
    tree.links.new(attr.outputs['Vector'], vt.inputs['Vector'])
    al = tree.nodes.new('ShaderNodeVectorMath')
    al.operation, al.location = 'LENGTH', (x - 680, y + 260)
    tree.links.new(attr.outputs['Vector'], al.inputs[0])
    has_attr = tree.nodes.new('ShaderNodeMath')
    has_attr.operation, has_attr.location = 'GREATER_THAN', (x - 520, y + 260)
    has_attr.inputs[1].default_value = 0.01
    tree.links.new(al.outputs['Value'], has_attr.inputs[0])
    n_mix = tree.nodes.new('ShaderNodeMix')
    n_mix.data_type, n_mix.clamp_factor, n_mix.location = 'VECTOR', True, (x - 500, y + 80)
    tree.links.new(has_attr.outputs['Value'], by_id(n_mix.inputs, 'Factor_Float'))
    tree.links.new(geom.outputs['Normal'], by_id(n_mix.inputs, 'A_Vector'))
    tree.links.new(vt.outputs['Vector'], by_id(n_mix.inputs, 'B_Vector'))
    eff_n = tree.nodes.new('ShaderNodeVectorMath')
    eff_n.operation, eff_n.location = 'NORMALIZE', (x - 340, y + 80)
    tree.links.new(by_id(n_mix.outputs, 'Result_Vector'), eff_n.inputs[0])
    ndv = tree.nodes.new('ShaderNodeVectorMath')
    ndv.operation, ndv.location = 'DOT_PRODUCT', (x - 340, y - 60)
    tree.links.new(eff_n.outputs['Vector'], ndv.inputs[0])
    tree.links.new(geom.outputs['Incoming'], ndv.inputs[1])
    fres = tree.nodes.new('ShaderNodeMath')
    fres.operation, fres.use_clamp, fres.location = 'SUBTRACT', True, (x - 200, y - 60)
    fres.inputs[0].default_value = 1.0
    tree.links.new(ndv.outputs['Value'], fres.inputs[1])
    return geom, fres.outputs['Value'], eff_n.outputs['Vector']
