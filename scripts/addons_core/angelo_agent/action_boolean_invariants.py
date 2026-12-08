# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Topological/volumetric invariants and bounded local coplanar cleanup for mesh_boolean."""

import math
import bmesh

from .refusal_codes import RefusalError

_COPLANAR_ANGLE = math.radians(0.1)


def _component_volumes(bm):
    """Per-component signed volumes and component count among vertices belonging to at least one face."""
    bm.verts.index_update()
    n = len(bm.verts)
    if n == 0 or len(bm.faces) == 0:
        return 0, []
    parent = list(range(n))
    active = [bool(v.link_faces) for v in bm.verts]

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for edge in bm.edges:
        if not edge.link_faces:
            continue
        ra, rb = find(edge.verts[0].index), find(edge.verts[1].index)
        if ra != rb:
            parent[ra] = rb
    comp_origin = {}
    comp_terms = {}
    for face in bm.faces:
        verts = list(face.verts)
        if len(verts) < 3:
            continue
        root = find(verts[0].index)
        origin = comp_origin.get(root)
        if origin is None:
            p0 = verts[0].co
            origin = (float(p0.x), float(p0.y), float(p0.z))
            comp_origin[root] = origin
        ox, oy, oz = origin
        coords = [(float(v.co.x) - ox, float(v.co.y) - oy, float(v.co.z) - oz) for v in verts]
        ax, ay, az = coords[0]
        terms = comp_terms.setdefault(root, [])
        for i in range(1, len(coords) - 1):
            bx, by, bz = coords[i]
            cx, cy, cz = coords[i + 1]
            terms.append(
                ax * (by * cz - bz * cy)
                + ay * (bz * cx - bx * cz)
                + az * (bx * cy - by * cx)
            )
    roots = {find(i) for i in range(n) if active[i]}
    return len(roots), [math.fsum(comp_terms.get(r, ())) / 6.0 for r in roots]


def bm_invariants_raw(bm, normals_fresh=False):
    """Exact unrounded topological and per-component volumetric invariants for a BMesh (``normals_fresh``: the caller
    just updated its normals, as mesh_transform.bake does)."""
    if not normals_fresh:
        bm.normal_update()
    v_count, e_count, f_count = len(bm.verts), len(bm.edges), len(bm.faces)
    boundary_edges = 0
    non_manifold_edges = 0
    for edge in bm.edges:
        if edge.is_boundary:
            boundary_edges += 1
        elif not edge.is_manifold:
            non_manifold_edges += 1
    loose_vertices = sum(1 for v in bm.verts if not v.link_faces)
    non_manifold_verts = sum(1 for v in bm.verts if v.link_faces and not v.is_manifold)
    watertight = (f_count > 0 and boundary_edges == 0 and non_manifold_edges == 0
                  and loose_vertices == 0 and non_manifold_verts == 0)
    components, comp_vols = _component_volumes(bm) if f_count > 0 else (0, [])
    genus = None
    if watertight and components > 0:
        chi = v_count - e_count + f_count
        if (2 * components - chi) % 2 == 0:
            genus = (2 * components - chi) // 2
    finite = all(math.isfinite(v) for v in comp_vols)
    signed_total = math.fsum(comp_vols) if finite else float('nan')
    abs_sum = math.fsum(abs(v) for v in comp_vols) if finite else float('nan')
    return {
        'watertight': watertight,
        'non_manifold_edges': non_manifold_edges,
        'boundary_edges': boundary_edges,
        'genus': genus,
        'raw_volume': abs_sum,
        'signed_volume': signed_total,
        'finite_volume': finite,
        'components': components,
    }


def public_invariants(raw):
    vol = raw['raw_volume'] if raw['finite_volume'] and math.isfinite(raw['raw_volume']) else 0.0
    return {
        'watertight': raw['watertight'],
        'non_manifold_edges': raw['non_manifold_edges'],
        'boundary_edges': raw['boundary_edges'],
        'genus': raw['genus'],
        'volume': round(vol, 9),
        'components': raw['components'],
    }


def bm_invariants(bm):
    """Compute exact topological and volumetric invariants for a BMesh."""
    return public_invariants(bm_invariants_raw(bm))


def mesh_invariants(mesh):
    """Compute topological invariants for a Blender Mesh datablock."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return bm_invariants(bm)
    finally:
        bm.free()


def is_single_plane(bm):
    """True when ``bm`` is a single 4-vertex planar quad (MANIFOLD TrimByPlane operand)."""
    if len(bm.faces) != 1 or len(bm.verts) != 4:
        return False
    bm.faces.ensure_lookup_table()
    face = bm.faces[0]
    if len(face.verts) != 4:
        return False
    bm.normal_update()
    n = face.normal
    if n.length <= 1e-12:
        return False
    p0 = face.verts[0].co
    span = max((v.co - p0).length for v in face.verts[1:])
    tol = max(1e-5, 1e-4 * span)
    return all(abs((v.co - p0).dot(n)) <= tol for v in face.verts[1:])


def bm_aabb(bm):
    if not len(bm.verts):
        return None
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))


def _in_any_box(co, boxes, pad):
    for lo, hi in boxes:
        if (lo[0] - pad <= co.x <= hi[0] + pad and lo[1] - pad <= co.y <= hi[1] + pad
                and lo[2] - pad <= co.z <= hi[2] + pad):
            return True
    return False


def cleanup_coplanar(bm, pre_raw, cut_boxes=()):
    """Strict local planar-angle dissolve verifying finite, scale-aware volume/genus/component preservation."""
    if bm.faces.layers.int.get('.sculpt_face_set') is not None:
        raise RefusalError(
            'cleanup_coplanar refused because target mesh has .sculpt_face_set face sets that dissolve cannot delimit',
            code='VALIDATION',
        )
    if not pre_raw['finite_volume']:
        return bm, pre_raw, False, 0
    candidate = bm.copy()
    try:
        if cut_boxes:
            pad = max(1e-3, 1e-3 * max(hi[i] - lo[i] for lo, hi in cut_boxes for i in range(3)))
            touched_faces = [f for f in candidate.faces if any(_in_any_box(v.co, cut_boxes, pad) for v in f.verts)]
            verts = list({v for f in touched_faces for v in f.verts})
            edges = list({e for f in touched_faces for e in f.edges})
        else:
            verts, edges = list(candidate.verts), list(candidate.edges)
        if not verts or not edges:
            candidate.free()
            return bm, pre_raw, False, 0
        bmesh.ops.dissolve_limit(
            candidate, angle_limit=_COPLANAR_ANGLE, use_dissolve_boundaries=False,
            verts=verts, edges=edges,
            delimit={'MATERIAL', 'SHARP', 'SEAM', 'UV'},
        )
        post_raw = bm_invariants_raw(candidate)
        vol_tol = max(1e-12, 1e-5 * abs(pre_raw['raw_volume']))
        safe = (
            len(candidate.faces) > 0
            and post_raw['finite_volume']
            and abs(post_raw['raw_volume'] - pre_raw['raw_volume']) <= vol_tol
            and abs(post_raw['signed_volume'] - pre_raw['signed_volume']) <= vol_tol
            and post_raw['components'] == pre_raw['components']
            and post_raw['genus'] == pre_raw['genus']
            and post_raw['non_manifold_edges'] <= pre_raw['non_manifold_edges']
            and post_raw['boundary_edges'] <= pre_raw['boundary_edges']
            and (not pre_raw['watertight'] or post_raw['watertight'])
        )
        if safe:
            dissolved = len(bm.faces) - len(candidate.faces)
            bm.free()
            return candidate, post_raw, True, dissolved
        candidate.free()
        return bm, pre_raw, False, 0
    except Exception:
        candidate.free()
        return bm, pre_raw, False, 0
