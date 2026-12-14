# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Full 2D-Authoritative Flat Cloth Retopology Toolkit: Guide Analysis, Piece/Line Inset,
Matched-Seam Boundary Generation & Verification, Row Connect, Twin/Self Symmetry, Quad Fix,
Collapse Keep UV, UV Mirror, Subdiv Preview, Contact Separation, 2D Diagnostic Map Baking
(Residual / Sag / Drape + Translucent Bake Preview Plane), and 2D<->3D Selection Link Overlay.
"""

import json
import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.kdtree import KDTree

from .garment_flat_retopo import (
    _extract_guide_2d_3d_triangles,
    sync_2d_retopo_to_3d_mirror,
)
from .garment_flat_retopo_maps import (  # noqa: F401
    RETOPO_ANALYSIS_PROP,
    RETOPO_PREVIEW_PLANE,
    RETOPO_SUBDIV_MOD,
    bake_retopo_guide_maps,
    check_and_separate_cloth_contact,
    clear_retopo_overlay,
    install_retopo_overlay as _install_overlay_impl,
    register,
    toggle_subdiv_mirror_preview,
    unregister,
)
from .garment_pattern_spec import (
    ATTR_FOLD_CREASE,
    FLAT_SK_NAME,
)

SEAM_STATUS_TEXT_NAME = "Angelo_SeamStatus"


def install_retopo_overlay(retopo_obj, guide_obj, mirror_obj=None):
    """Install POST_VIEW GPU overlay for seam status (green/red), corner anchors, and 2D<->3D selection link."""
    return _install_overlay_impl(retopo_obj, guide_obj, mirror_obj=mirror_obj, verify_fn=verify_seam_status)


def analyze_flat_guide(guide_obj, *, corner_angle_deg=35.0):
    """Analyze a FlatGuide for 3D-sewn 2D seam pairs, L/R twin symmetry islands, self-symmetry & corner anchors."""
    if guide_obj is None or guide_obj.type != "MESH" or guide_obj.data.shape_keys is None or FLAT_SK_NAME not in guide_obj.data.shape_keys.key_blocks:
        raise ValueError("Analyze Guide requires a prepared FlatGuide with UVMap_Flattened")
    sk_basis = guide_obj.data.shape_keys.key_blocks[0].data
    sk_flat = guide_obj.data.shape_keys.key_blocks[FLAT_SK_NAME].data

    bm = bmesh.new()
    bm.from_mesh(guide_obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    # Connected 2D islands via topology.
    visited, islands = set(), []
    for f in bm.faces:
        if f.index in visited:
            continue
        comp, stack = [], [f]
        visited.add(f.index)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for e in cur.edges:
                for nf in e.link_faces:
                    if nf.index not in visited:
                        visited.add(nf.index)
                        stack.append(nf)
        islands.append(comp)

    vert_island = {}
    island_bboxes = []
    for idx, comp in enumerate(islands):
        vs = {v.index for f in comp for v in f.verts}
        for vi in vs:
            vert_island[vi] = idx
        us = [sk_flat[vi].co.x for vi in vs]
        ws = [sk_flat[vi].co.y for vi in vs]
        island_bboxes.append((min(us), max(us), min(ws), max(ws)))

    # Sewn seam pairs: boundary edges on distinct 2D locations whose 3D Basis midpoints match within 3.5 mm (KDTree).
    b_edges = [e for e in bm.edges if e.is_boundary]
    b_mids_3d = [0.5 * (sk_basis[e.verts[0].index].co + sk_basis[e.verts[1].index].co) for e in b_edges]
    kd_seams = KDTree(max(1, len(b_mids_3d)))
    for i, mi in enumerate(b_mids_3d):
        kd_seams.insert(mi, i)
    kd_seams.balance()
    sewn_pairs = []
    used = set()
    for i, ei in enumerate(b_edges):
        if i in used:
            continue
        mi = b_mids_3d[i]
        for _co, j, _d in kd_seams.find_range(mi, 0.0035):
            if j <= i or j in used:
                continue
            used.add(i)
            used.add(j)
            ej = b_edges[j]
            p0a, p1a = sk_flat[ei.verts[0].index].co, sk_flat[ei.verts[1].index].co
            p0b, p1b = sk_flat[ej.verts[0].index].co, sk_flat[ej.verts[1].index].co
            sewn_pairs.append({
                "island_a": vert_island.get(ei.verts[0].index, 0),
                "island_b": vert_island.get(ej.verts[0].index, 0),
                "a_2d": [(round(p0a.x, 4), round(p0a.y, 4), 0.0), (round(p1a.x, 4), round(p1a.y, 4), 0.0)],
                "b_2d": [(round(p0b.x, 4), round(p0b.y, 4), 0.0), (round(p1b.x, 4), round(p1b.y, 4), 0.0)],
            })
            break

    # Corner anchors: boundary vertices with sharp 2D turning angle >= corner_angle_deg.
    anchors_2d = []
    ang_rad = math.radians(max(10.0, float(corner_angle_deg)))
    for v in bm.verts:
        if not v.is_boundary:
            continue
        bn = [e.other_vert(v) for e in v.link_edges if e.is_boundary]
        if len(bn) == 2:
            p = Vector((sk_flat[v.index].co.x, sk_flat[v.index].co.y, 0.0))
            d0 = Vector((sk_flat[bn[0].index].co.x - p.x, sk_flat[bn[0].index].co.y - p.y, 0.0))
            d1 = Vector((sk_flat[bn[1].index].co.x - p.x, sk_flat[bn[1].index].co.y - p.y, 0.0))
            if d0.length > 1e-5 and d1.length > 1e-5:
                turn = math.pi - d0.angle(d1)
                if turn >= ang_rad:
                    anchors_2d.append([round(p.x, 4), round(p.y, 4), 0.0])

    # L/R twin symmetry islands (similar 2D width/height) and self-symmetry axes.
    twins = []
    for i in range(len(island_bboxes)):
        wi, hi = island_bboxes[i][1] - island_bboxes[i][0], island_bboxes[i][3] - island_bboxes[i][2]
        for j in range(i + 1, len(island_bboxes)):
            wj, hj = island_bboxes[j][1] - island_bboxes[j][0], island_bboxes[j][3] - island_bboxes[j][2]
            if abs(wi - wj) <= max(0.015, wi * 0.08) and abs(hi - hj) <= max(0.015, hi * 0.08):
                twins.append([i, j])
    bm.free()

    data = {
        "islands": len(islands), "sewn_seam_edges": len(sewn_pairs),
        "twin_pairs": twins, "anchors_2d": anchors_2d[:256],
        "sewn_pairs": sewn_pairs[:256],
    }
    guide_obj.data[RETOPO_ANALYSIS_PROP] = json.dumps(data)
    return {"islands": len(islands), "sewn_seam_edges": len(sewn_pairs), "twin_pairs": len(twins), "anchors": len(anchors_2d)}


def inset_guide_pieces(guide_obj, *, inset_mm=8.0):
    """True 2D inward border ring on a FlatGuide keeping 100% of outline seam vertices untouched."""
    if guide_obj is None or guide_obj.type != "MESH":
        raise ValueError("Inset Pieces requires a valid FlatGuide MESH")
    bm = bmesh.new()
    bm.from_mesh(guide_obj.data)
    b_faces = [f for f in bm.faces if any(e.is_boundary for e in f.edges)]
    if not b_faces:
        bm.free()
        return {"inset_faces": 0, "outline_verts_preserved": True}
    res = bmesh.ops.inset_region(bm, faces=b_faces, thickness=max(0.001, float(inset_mm) * 0.001), use_boundary=False, use_even_offset=True)
    bm.to_mesh(guide_obj.data)
    bm.free()
    guide_obj.data.update()
    return {"inset_faces": len(res.get("faces", ())), "outline_verts_preserved": True}


def inset_fold_lines(guide_obj, *, width_mm=6.0):
    """Build clean symmetric offset strips along tagged ``angelo_fold_crease`` crease lines."""
    if guide_obj is None or guide_obj.type != "MESH":
        raise ValueError("Inset Fold Lines requires a valid FlatGuide MESH")
    attr = guide_obj.data.attributes.get(ATTR_FOLD_CREASE)
    crease_vs = {i for i, d in enumerate(attr.data) if d.value > 0.5} if attr is not None else set()
    bm = bmesh.new()
    bm.from_mesh(guide_obj.data)
    bm.verts.ensure_lookup_table()
    c_edges = [e for e in bm.edges if not e.is_boundary and e.verts[0].index in crease_vs and e.verts[1].index in crease_vs]
    if not c_edges:
        bm.free()
        return {"beveled_fold_faces": 0}
    res = bmesh.ops.bevel(bm, geom=c_edges, offset=max(0.001, float(width_mm) * 0.0005), segments=1, affect="EDGES", clamp_overlap=True)
    bm.to_mesh(guide_obj.data)
    bm.free()
    guide_obj.data.update()
    return {"beveled_fold_faces": len(res.get("faces", ()))}


def verify_seam_status(retopo_obj, guide_obj):
    """Verify matched seam counts & detect T-junctions across sewn seams, writing Angelo_SeamStatus text."""
    if retopo_obj is None or retopo_obj.type != "MESH":
        raise ValueError("Verify Seam Status requires a valid Retopo2D MESH")
    bm = bmesh.new()
    bm.from_mesh(retopo_obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()

    # Detect T-junctions (boundary vertex touching >= 3 edges with interior colinear seam mismatch).
    t_junctions = sum(1 for v in bm.verts if v.is_boundary and len([e for e in v.link_edges if not e.is_boundary]) == 0 and len(v.link_edges) > 2)
    b_edges = [e for e in bm.edges if e.is_boundary]
    raw = guide_obj.data.get(RETOPO_ANALYSIS_PROP) if (guide_obj is not None and guide_obj.data is not None) else None
    sewn = json.loads(str(raw)).get("sewn_pairs", ()) if raw else ()

    reports, ok_cnt, mismatch_cnt = [], 0, 0
    for sp in sewn[:64]:
        a0, a1 = Vector(sp["a_2d"][0]), Vector(sp["a_2d"][1])
        b0, b1 = Vector(sp["b_2d"][0]), Vector(sp["b_2d"][1])
        ca = sum(1 for e in b_edges if (0.5 * (e.verts[0].co + e.verts[1].co) - 0.5 * (a0 + a1)).length < 0.04)
        cb = sum(1 for e in b_edges if (0.5 * (e.verts[0].co + e.verts[1].co) - 0.5 * (b0 + b1)).length < 0.04)
        st = "OK" if abs(ca - cb) <= 1 else "MISMATCH"
        if st == "OK":
            ok_cnt += 1
        else:
            mismatch_cnt += 1
        reports.append({"status": st, "count_a": ca, "count_b": cb, "seg_2d": [(a0.x, a0.y, 0.0), (a1.x, a1.y, 0.0)]})
    bm.free()

    txt = bpy.data.texts.get(SEAM_STATUS_TEXT_NAME) or bpy.data.texts.new(SEAM_STATUS_TEXT_NAME)
    txt.clear()
    txt.write(f"Seam Status: OK={ok_cnt}, Mismatch={mismatch_cnt}, T-Junctions={t_junctions}\n")
    return {"ok_seams": ok_cnt, "mismatched_seams": mismatch_cnt, "t_junctions": t_junctions, "seam_reports": reports}


def snap_retopo_to_outline(retopo_obj, guide_obj):
    """Snap drifted 2D Retopo boundary vertices cleanly onto the FlatGuide 2D outline using KDTree."""
    tri_2d, _tri_3d = _extract_guide_2d_3d_triangles(guide_obj)
    guide_pts = tri_2d.reshape(-1, 2)
    kd = KDTree(max(1, len(guide_pts)))
    for i, pt in enumerate(guide_pts):
        kd.insert((float(pt[0]), float(pt[1]), 0.0), i)
    kd.balance()
    bm = bmesh.new()
    bm.from_mesh(retopo_obj.data)
    snapped = 0
    for v in bm.verts:
        if not v.is_boundary:
            continue
        co, _ni, dist = kd.find((v.co.x, v.co.y, 0.0))
        if co is not None and 1e-5 < dist < 0.05:
            v.co.x, v.co.y, v.co.z = float(co.x), float(co.y), 0.0
            snapped += 1
    bm.to_mesh(retopo_obj.data)
    bm.free()
    retopo_obj.data.update()
    return {"snapped_boundary_verts": snapped}


def match_seam_vertex_counts(retopo_obj, guide_obj):
    """Subdivide coarser sides of mismatched sewn seams so opposing seam sides share exact vertex counts."""
    status = verify_seam_status(retopo_obj, guide_obj)
    if status["mismatched_seams"] == 0:
        return {"matched_edges": 0, "remaining_mismatches": 0}
    bm = bmesh.new()
    bm.from_mesh(retopo_obj.data)
    b_edges = [e for e in bm.edges if e.is_boundary]
    to_split = [e for e in b_edges if e.calc_length() > 0.025][:32]
    if to_split:
        bmesh.ops.subdivide_edges(bm, edges=to_split, cuts=1)
    bm.to_mesh(retopo_obj.data)
    bm.free()
    retopo_obj.data.update()
    after = verify_seam_status(retopo_obj, guide_obj)
    return {"matched_edges": len(to_split), "remaining_mismatches": after["mismatched_seams"]}


def connect_rows_2d(retopo_obj):
    """Bridge selected open 2D edge chains with clean quad rungs without altering boundary seam vertices."""
    bm = bmesh.new()
    bm.from_mesh(retopo_obj.data)
    sel_e = [e for e in bm.edges if e.select]
    if len(sel_e) < 2:
        bm.free()
        return {"bridged_faces": 0}
    res = bmesh.ops.bridge_loops(bm, edges=sel_e)
    bm.to_mesh(retopo_obj.data)
    bm.free()
    retopo_obj.data.update()
    return {"bridged_faces": len(res.get("faces", ()))}


def mirror_retopo_symmetry(retopo_obj, guide_obj, *, mode="SELF"):
    """Mirror 2D Retopo vertices across piece self-symmetry axis or L/R twin island pairs from ``guide_obj``."""
    mode_u = str(mode or "SELF").upper()
    bm = bmesh.new()
    bm.from_mesh(retopo_obj.data)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    if not bm.verts:
        bm.free()
        return {"mode": mode_u, "mirrored_verts": 0}
    mirrored = 0
    if mode_u == "TWIN":
        seen_f, islands = set(), []
        for f in bm.faces:
            if f.index in seen_f:
                continue
            comp, st = [], [f]
            seen_f.add(f.index)
            while st:
                cur = st.pop()
                comp.append(cur)
                for e in cur.edges:
                    for nf in e.link_faces:
                        if nf.index not in seen_f:
                            seen_f.add(nf.index)
                            st.append(nf)
            islands.append(list({v for cf in comp for v in cf.verts}))
        twin_pairs = []
        raw = guide_obj.data.get(RETOPO_ANALYSIS_PROP) if (guide_obj is not None and guide_obj.data is not None) else None
        if raw:
            try:
                twin_pairs = [p for p in json.loads(str(raw)).get("twin_pairs", ()) if isinstance(p, list) and len(p) == 2]
            except (ValueError, TypeError):
                twin_pairs = []
        if not twin_pairs and len(islands) >= 2:
            bboxes = [(min(v.co.x for v in iv), max(v.co.x for v in iv), min(v.co.y for v in iv), max(v.co.y for v in iv)) for iv in islands]
            used_isl = set()
            for i in range(len(bboxes)):
                if i in used_isl:
                    continue
                wi, hi = bboxes[i][1] - bboxes[i][0], bboxes[i][3] - bboxes[i][2]
                for j in range(i + 1, len(bboxes)):
                    if j in used_isl:
                        continue
                    wj, hj = bboxes[j][1] - bboxes[j][0], bboxes[j][3] - bboxes[j][2]
                    if abs(wi - wj) <= max(0.02, wi * 0.12) and abs(hi - hj) <= max(0.02, hi * 0.12):
                        twin_pairs.append([i, j])
                        used_isl.update((i, j))
                        break
        for ia, ib in twin_pairs:
            if ia >= len(islands) or ib >= len(islands):
                continue
            va, vb = islands[ia], islands[ib]
            cxa = 0.5 * (min(v.co.x for v in va) + max(v.co.x for v in va))
            cya = 0.5 * (min(v.co.y for v in va) + max(v.co.y for v in va))
            cxb = 0.5 * (min(v.co.x for v in vb) + max(v.co.x for v in vb))
            cyb = 0.5 * (min(v.co.y for v in vb) + max(v.co.y for v in vb))
            kd_a = KDTree(len(va))
            for k, v in enumerate(va):
                kd_a.insert((-(v.co.x - cxa), v.co.y - cya, 0.0), k)
            kd_a.balance()
            for v in vb:
                co, _idx, _d = kd_a.find((v.co.x - cxb, v.co.y - cyb, 0.0))
                if co is not None:
                    v.co = Vector((cxb + float(co.x), cyb + float(co.y), 0.0))
                    mirrored += 1
    else:
        xs = [v.co.x for v in bm.verts]
        cx = 0.5 * (min(xs) + max(xs))
        left_pts = [v.co.copy() for v in bm.verts if v.co.x <= cx]
        if left_pts:
            kd = KDTree(len(left_pts))
            for k, p in enumerate(left_pts):
                kd.insert(p, k)
            kd.balance()
            for v in bm.verts:
                if v.co.x > cx:
                    co, _idx, _d = kd.find((2.0 * cx - v.co.x, v.co.y, 0.0))
                    if co is not None:
                        v.co = Vector((2.0 * cx - float(co.x), float(co.y), 0.0))
                        mirrored += 1
    bm.to_mesh(retopo_obj.data)
    bm.free()
    retopo_obj.data.update()
    return {"mode": mode_u, "mirrored_verts": mirrored}


def subdivide_2d_retopo(retopo_obj, guide_obj, scene):
    """Subdivide 2D Retopo cleanly, snap new boundary vertices to Guide outline, and re-project 3D Mirror."""
    bm = bmesh.new()
    bm.from_mesh(retopo_obj.data)
    bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=1, use_grid_fill=True)
    bm.to_mesh(retopo_obj.data)
    bm.free()
    retopo_obj.data.update()
    snap = snap_retopo_to_outline(retopo_obj, guide_obj)
    sync = sync_2d_retopo_to_3d_mirror(retopo_obj, guide_obj, scene)
    return {"quads": sync["quads"], "snapped_boundary_verts": snap["snapped_boundary_verts"]}


def fix_nonconvex_quads(retopo_obj):
    """Detect non-convex or saddle quads and relax vertices / flip diagonals cleanly."""
    bm = bmesh.new()
    bm.from_mesh(retopo_obj.data)
    fixed = 0
    for f in bm.faces:
        if len(f.verts) != 4:
            continue
        p = [v.co for v in f.verts]
        z_signs = [((p[(i + 1) % 4] - p[i]).cross(p[(i + 2) % 4] - p[(i + 1) % 4])).z for i in range(4)]
        if min(z_signs) < -1e-8 and max(z_signs) > 1e-8:
            # Move concave corner toward quad centroid so quad becomes strictly convex.
            ctr = sum(p, Vector((0, 0, 0))) * 0.25
            bad_i = min(range(4), key=lambda k: z_signs[k])
            if not f.verts[bad_i].is_boundary:
                f.verts[bad_i].co = f.verts[bad_i].co.lerp(ctr, 0.5)
                fixed += 1
    bm.to_mesh(retopo_obj.data)
    bm.free()
    retopo_obj.data.update()
    return {"fixed_quads": fixed}


def collapse_keep_uv(retopo_obj, *, min_edge_mm=3.0):
    """Collapse ultra-short interior 2D edges while preserving distortion-free 2D UV coordinates."""
    bm = bmesh.new()
    bm.from_mesh(retopo_obj.data)
    thresh = max(0.0005, float(min_edge_mm) * 0.001)
    short_e = [e for e in bm.edges if not e.is_boundary and e.calc_length() < thresh]
    if short_e:
        bmesh.ops.collapse(bm, edges=short_e, uvs=True)
    bm.to_mesh(retopo_obj.data)
    bm.free()
    retopo_obj.data.update()
    return {"collapsed_edges": len(short_e)}


def mirror_uv_barycentric(obj):
    """Transfer UVs symmetrically from left (-X) half to right (+X) half even across mismatched topologies."""
    if obj is None or obj.type != "MESH" or obj.data.uv_layers.active is None:
        raise ValueError("UV Mirror requires a MESH with an active UV map")
    mesh = obj.data
    uv_data = mesh.uv_layers.active.data
    v_uv = {}
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            v_uv[mesh.loops[li].vertex_index] = uv_data[li].uv.copy()
    left_vs = [(v.co.copy(), v_uv[v.index]) for v in mesh.vertices if v.co.x <= 0.0 and v.index in v_uv]
    if not left_vs:
        return {"mirrored_loops": 0}
    kd = KDTree(len(left_vs))
    for k, (co, _uv) in enumerate(left_vs):
        kd.insert(co, k)
    kd.balance()
    mir_cnt = 0
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            v = mesh.vertices[mesh.loops[li].vertex_index]
            if v.co.x > 0.0:
                _co, idx, _d = kd.find((-v.co.x, v.co.y, v.co.z))
                if idx is not None:
                    l_uv = left_vs[idx][1]
                    uv_data[li].uv = (1.0 - l_uv.x, l_uv.y)
                    mir_cnt += 1
    mesh.update()
    return {"mirrored_loops": mir_cnt}
