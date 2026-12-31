# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D floating Drawing Panel generation for Angelo's Stylized Hair Toolkit."""

import json
import math

import bpy
from mathutils import Matrix, Vector

from . import hair_sculpt_math as hmath
from .hair_sculpt_spec import PANEL_META_PROP, PANEL_TAG, SCALP_REF_PROP
from .refusal_codes import RefusalError


def _smoothstep(t):
    s = hmath.clamp(t, 0.0, 1.0)
    return s * s * (3.0 - 2.0 * s)


def _panel_grid_points(preset, frame, clearance_m, width, length, arch, su, sv, side_sign=1.0):
    """Build structured ``(sv + 1, su + 1)`` 3D quad grid points for a Drawing Panel."""
    hc = frame['center']
    rx, ry, rz = frame['radii']
    head_h = frame['head_height']
    eye_z = frame['eye_z']
    pad = clearance_m

    grid = []
    for iv in range(sv + 1):
        vf = iv / float(sv)
        row = []
        for iu in range(su + 1):
            uf = iu / float(su)
            if preset == 'FRONT_BANGS':
                th = (uf * 2.0 - 1.0) * min(1.15, max(0.35, width / max(rx, 0.05) * 0.42))
                z_top = hc.z + rz * 0.90
                z_bot = eye_z - 0.10 * head_h * (length / 0.26)
                z_i = z_top + (z_bot - z_top) * vf
                phi = math.asin(hmath.clamp((z_i - hc.z) / max(rz, 1e-4), -0.85, 0.94))
                loft = pad + arch * 0.045 * math.sin(math.pi * vf)
                cp = math.cos(phi)
                p = (hc.x + (rx + loft) * cp * math.sin(th), hc.y - (ry + loft) * cp * math.cos(th), z_i)
            elif preset == 'SIDE_LOCKS':
                th0 = side_sign * (0.95 + 0.55 * uf)
                z_top = hc.z + rz * 0.78
                z_bot = z_top - max(length, head_h * 0.75)
                z_i = z_top + (z_bot - z_top) * vf
                dz = (z_i - hc.z) / max(rz, 1e-4)
                drape = 1.0 - _smoothstep((dz + 0.70) / 0.85)
                phi = math.asin(hmath.clamp(dz, -0.82, 0.94))
                lat = math.cos(phi) * (1.0 - drape) + 1.06 * drape
                flare = pad + arch * 0.03 * math.sin(math.pi * vf) + 0.016 * drape
                p = (hc.x + (rx * lat + flare) * math.sin(th0),
                     hc.y - (ry * lat + flare) * math.cos(th0) - 0.015 * drape, z_i)
            elif preset == 'BACK_SHELL':
                th = 1.15 + uf * (2.0 * math.pi - 2.30)
                if th > math.pi:
                    th -= 2.0 * math.pi
                z_top = hc.z + rz * 0.86
                z_bot = z_top - max(length, head_h * 1.15)
                z_i = z_top + (z_bot - z_top) * vf
                dz = (z_i - hc.z) / max(rz, 1e-4)
                drape = 1.0 - _smoothstep((dz + 0.70) / 0.85)
                phi = math.asin(hmath.clamp(dz, -0.82, 0.94))
                lat = math.cos(phi) * (1.0 - drape) + 1.08 * drape
                flare = pad + arch * 0.04 * (vf ** 1.1) + 0.018 * math.sin(math.pi * vf)
                p = (hc.x + (rx * lat + flare) * math.sin(th),
                     hc.y - (ry * lat + flare) * math.cos(th) + 0.025 * drape, z_i)
            elif preset == 'CROWN_CAP':
                th = 2.0 * math.pi * uf - math.pi
                phi = 1.44 - vf * 1.25
                cp = math.cos(phi)
                loft = pad + arch * 0.018 * math.sin(math.pi * vf)
                p = (hc.x + (rx + loft) * cp * math.sin(th),
                     hc.y - (ry + loft) * cp * math.cos(th),
                     hc.z + (rz + loft) * math.sin(phi))
            elif preset == 'LAYER_SHELL':
                if side_sign < 0.0:
                    th = -math.pi * uf
                elif side_sign > 1.5:
                    th = math.pi * uf
                else:
                    th = (uf * 2.0 - 1.0) * math.pi
                z_top = hc.z + rz * 0.94
                z_bot = z_top - max(length, head_h * 0.95)
                z_i = z_top + (z_bot - z_top) * vf
                dz = (z_i - hc.z) / max(rz, 1e-4)
                drape = 1.0 - _smoothstep((dz + 0.55) / 0.90)
                phi = math.asin(hmath.clamp(dz, -0.82, 0.94))
                lat = math.cos(phi) * (1.0 - drape) + 1.04 * drape
                loft = pad + arch * 0.025 * math.sin(math.pi * vf) + 0.012 * drape
                p = (hc.x + (rx * lat + loft) * math.sin(th),
                     hc.y - (ry * lat + loft) * math.cos(th), z_i)
            else:  # FREE_RIBBON
                p = ((uf - 0.5) * width, -arch * length * math.sin(math.pi * vf), -vf * length)
            row.append(p)
        grid.append(row)
    return grid


def build_panel_object(
    name, preset, head_obj=None, *, estimate_head_frame_fn, populate_mesh_fn,
    build_world_bvh_fn=None, project_points_fn=None,
    side='BOTH', clearance_mm=6.0, width=0.22, length=0.26, arch=0.22,
    segments_u=8, segments_v=10, track_id=None, head_name=None, depsgraph=None,
):
    """Create a 3D floating Drawing Panel mesh object anchored to ``head_obj`` (or standalone)."""
    track = (lambda blk: track_id(blk)) if callable(track_id) else (lambda blk: blk)
    anchored = head_obj is not None and preset != 'FREE_RIBBON'
    local_hc = Vector((0.0, 0.0, 0.0))
    axis_scales = (1.0, 1.0, 1.0)
    mirrored = False
    if head_obj is not None:
        raw_frame = estimate_head_frame_fn(head_obj, depsgraph=depsgraph)
        if anchored:
            m3 = head_obj.matrix_world.to_3x3()
            det = m3.determinant()
            if not math.isfinite(det) or abs(det) < 1e-12:
                raise RefusalError(
                    f'Head mesh {head_obj.name!r} has zero scale; restore positive scale before adding a panel',
                    code='VALIDATION',
                )
            mirrored = det < 0.0
            sx, sy, sz = (max(m3.col[i].length, 1e-6) for i in range(3))
            axis_scales = (sx, sy, sz)
            local_hc = raw_frame['center'].copy()
            # Build anchored panel in head-aligned metric space (world metres), then map to head-local.
            frame = {
                'center': Vector((0.0, 0.0, 0.0)),
                'radii': [raw_frame['radii'][0] * sx, raw_frame['radii'][1] * sy, raw_frame['radii'][2] * sz],
                'head_height': raw_frame['head_height'] * sz,
                'eye_z': (raw_frame['eye_z'] - local_hc.z) * sz,
            }
            ref_c = (0.0, 0.0, 0.0)
        else:
            frame = raw_frame
            ref_c = None
    else:
        frame = {'center': Vector((0.0, 0.0, 0.0)), 'radii': [0.10, 0.11, 0.12], 'head_height': 0.24, 'eye_z': -0.01}
        ref_c = None if preset == 'FREE_RIBBON' else (0.0, 0.0, 0.0)

    clearance_m = float(clearance_mm) * 0.001
    su, sv = max(2, int(segments_u)), max(2, int(segments_v))
    if preset == 'SIDE_LOCKS':
        sides = (1.0, -1.0) if side == 'BOTH' else ((-1.0,) if side == 'RIGHT' else (1.0,))
    elif preset == 'LAYER_SHELL':
        sides = (0.0,) if side == 'BOTH' else ((-1.0,) if side == 'RIGHT' else (2.0,))
    else:
        sides = (1.0,)

    all_verts, all_faces, all_uvs, islands_meta = [], [], [], []
    sx, sy, sz = axis_scales
    for island_idx, sgn in enumerate(sides):
        grid = _panel_grid_points(preset, frame, clearance_m, float(width), float(length), float(arch), su, sv, sgn)
        base_idx = len(all_verts)
        face_start = len(all_faces)
        n_v, n_u = len(grid), len(grid[0])
        metric_verts = [pt for row in grid for pt in row]
        if anchored:
            all_verts.extend(
                (local_hc.x + mx / sx, local_hc.y + my / sy, local_hc.z + mz / sz)
                for mx, my, mz in metric_verts
            )
        else:
            all_verts.extend(metric_verts)
        local_faces, local_uvs = [], []
        for iv in range(n_v - 1):
            v0, v1 = iv / float(n_v - 1), (iv + 1) / float(n_v - 1)
            for iu in range(n_u - 1):
                u0, u1 = iu / float(n_u - 1), (iu + 1) / float(n_u - 1)
                a = base_idx + iv * n_u + iu
                b = base_idx + iv * n_u + (iu + 1)
                c = base_idx + (iv + 1) * n_u + (iu + 1)
                d = base_idx + (iv + 1) * n_u + iu
                local_faces.append((a, b, c, d))
                local_uvs.append(((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
        flipped = False
        if ref_c is not None and local_faces:
            score = sum(
                hmath.v_dot(
                    hmath._quad_normal(
                        metric_verts[a - base_idx], metric_verts[b - base_idx],
                        metric_verts[c - base_idx], metric_verts[d - base_idx],
                    ),
                    hmath.v_sub(metric_verts[a - base_idx], ref_c),
                )
                for a, b, c, d in local_faces
            )
            if (score < 0.0) ^ mirrored:
                flipped = True
                local_faces = [(a, d, c, b) for a, b, c, d in local_faces]
                local_uvs = [(u0, u3, u2, u1) for u0, u1, u2, u3 in local_uvs]
        # Compute outward sign for evaluate_panel_uv's v_cross(tv, tu) directly against ref_c
        outward_sign = 1.0
        if ref_c is not None and n_v >= 2 and n_u >= 2:
            mi, mj = n_v // 2, n_u // 2
            p00 = metric_verts[max(0, mi - 1) * n_u + max(0, mj - 1)]
            p10 = metric_verts[max(0, mi - 1) * n_u + min(n_u - 1, mj)]
            p01 = metric_verts[min(n_v - 1, mi) * n_u + max(0, mj - 1)]
            n_eval = hmath.v_cross(hmath.v_sub(p01, p00), hmath.v_sub(p10, p00))
            if hmath.v_dot(n_eval, hmath.v_sub(p00, ref_c)) < 0.0:
                outward_sign = -1.0
        islands_meta.append({
            'index': island_idx,
            'vert_start': base_idx,
            'vert_count': n_v * n_u,
            'face_start': face_start,
            'face_count': len(local_faces),
            'segments_u': int(su),
            'segments_v': int(sv),
            'outward_sign': outward_sign,
            'flipped': flipped,
            'mirror_island': (1 - island_idx) if len(sides) == 2 else island_idx,
            'mirror_flip_u': (len(sides) != 2),
        })
        all_faces.extend(local_faces)
        all_uvs.extend(local_uvs)

    # Enforce real body/shoulder clearance in world metric space so BACK_SHELL never pierces shoulders!
    if anchored and head_obj is not None and build_world_bvh_fn is not None and project_points_fn is not None:
        mw = head_obj.matrix_world
        mw_inv = mw.inverted()
        bvh_w = build_world_bvh_fn(head_obj, depsgraph=depsgraph)
        ref_w = tuple(mw @ local_hc)
        world_pts = [tuple(mw @ Vector(co)) for co in all_verts]
        cleared_w = project_points_fn(world_pts, bvh_w, clearance_m=clearance_m, ref_center=ref_w)
        all_verts = [tuple(mw_inv @ Vector(co)) for co in cleared_w]

    mesh = track(bpy.data.meshes.new(name))
    populate_mesh_fn(mesh, all_verts, all_faces, all_uvs)
    obj = track(bpy.data.objects.new(name, mesh))
    obj[PANEL_TAG] = True
    logical_head = head_name if head_name is not None else (head_obj.name if head_obj is not None else '')
    if logical_head:
        obj[SCALP_REF_PROP] = logical_head
    obj[PANEL_META_PROP] = json.dumps({
        'preset': preset, 'side': side, 'clearance_mm': float(clearance_mm),
        'head': logical_head, 'segments_u': int(su), 'segments_v': int(sv),
        'islands': islands_meta,
    }, sort_keys=True)
    obj.show_wire = True
    obj.hide_render = True
    if anchored:
        obj.parent = head_obj
        obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.location = (0.0, 0.0, 0.0)
        obj.rotation_euler = (0.0, 0.0, 0.0)
        obj.scale = (1.0, 1.0, 1.0)
    return obj
