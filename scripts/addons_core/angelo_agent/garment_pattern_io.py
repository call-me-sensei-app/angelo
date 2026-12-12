# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 2D sewing-pattern mesh builder, DXF/SVG file I/O, and 3D Mesh-to-2D-Pattern extraction."""

import json
import math
import os
from pathlib import Path

from .garment_pattern_parsers import (  # noqa: F401
    export_dxf_patterns,
    export_svg_pattern,
    export_svg_patterns,
    parse_dxf_patterns,
    parse_length_expression,
    parse_svg_patterns,
)
from .garment_pattern_spec import SEAM_PAIRS_PROP
from .garment_studio_spec import PATTERN_META_PROP


def _loop_area_2d(pts):
    if len(pts) < 3:
        return 0.0
    return abs(0.5 * sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts))))


def _extract_mesh_boundary_pieces(obj, label="Pattern"):
    """Walk ALL connected boundary loops per mesh island, selecting each island's outer perimeter."""
    import bmesh

    if obj is None or obj.type != "MESH" or not obj.data.vertices:
        raise ValueError(f"{label} export requires a valid MESH pattern")
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    b_edges_all = [e for e in bm.edges if e.is_boundary]
    if not b_edges_all:
        bm.free()
        raise ValueError("Pattern mesh has no open boundary outline to export")
    all_b_verts = {v for e in b_edges_all for v in e.verts}
    use_z = (max(v.co.z for v in all_b_verts) - min(v.co.z for v in all_b_verts)) >= (
        max(v.co.y for v in all_b_verts) - min(v.co.y for v in all_b_verts)
    )

    visited_f, islands = set(), []
    for f in bm.faces:
        if f.index in visited_f:
            continue
        comp, stack = [], [f]
        visited_f.add(f.index)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for e in cur.edges:
                for nf in e.link_faces:
                    if nf.index not in visited_f:
                        visited_f.add(nf.index)
                        stack.append(nf)
        islands.append(comp)

    meta = json.loads(str(obj.data.get(PATTERN_META_PROP, "{}"))) if PATTERN_META_PROP in obj.data else {}
    pieces = []
    for idx, comp in enumerate(islands):
        comp_edges = {e for f in comp for e in f.edges if e.is_boundary}
        if not comp_edges:
            continue
        adj = {}
        for e in comp_edges:
            a, b = e.verts[0], e.verts[1]
            adj.setdefault(a, []).append((b, e))
            adj.setdefault(b, []).append((a, e))
        used_e, loops = set(), []
        for start_e in comp_edges:
            if start_e in used_e:
                continue
            start_v = start_e.verts[0]
            loop, cur, prev_e = [], start_v, None
            for _ in range(len(comp_edges) + 2):
                loop.append((float(cur.co.x), float(cur.co.z if use_z else cur.co.y)))
                nxt_pair = next(((nv, ne) for nv, ne in adj.get(cur, ()) if ne is not prev_e and ne not in used_e), None)
                if nxt_pair is None:
                    break
                nv, ne = nxt_pair
                used_e.add(ne)
                prev_e, cur = ne, nv
                if cur is start_v:
                    break
            if len(loop) >= 3:
                loops.append(loop)
        if not loops:
            continue
        loops.sort(key=_loop_area_2d, reverse=True)
        outer = loops[0]
        pname = obj.name if len(islands) == 1 else f"{obj.name}_{idx + 1}"
        pieces.append({
            "name": pname,
            "outline": outer,
            "internal_lines": meta.get("internal_lines", []) if idx == 0 else [],
            "notches": meta.get("notches", []) if idx == 0 else [],
        })
    bm.free()
    if not pieces:
        raise ValueError("Pattern mesh has no closed boundary outline to export")
    return pieces


def _extract_mesh_boundary_piece(obj, label="Pattern"):
    return _extract_mesh_boundary_pieces(obj, label=label)[0]


def _check_pattern_path_allowed(filepath):
    """Resolve ``filepath`` (including ``~`` and symlinks) and enforce ``policy_deny_read``."""
    from . import policy_deny_read

    raw = str(filepath)
    if raw.startswith("//"):
        try:
            import bpy
            raw = bpy.path.abspath(raw)
        except ImportError:
            pass
    p = Path(os.path.abspath(os.path.expanduser(raw)))
    real = Path(os.path.realpath(p))
    if policy_deny_read.denies(p) or policy_deny_read.denies(real):
        raise policy_deny_read.Denied(policy_deny_read.TOOL_DENIED)
    return p


def export_mesh_to_dxf(obj, filepath, *, unit="mm"):
    """Export all 2D pattern panel islands' outer outlines, internal lines, and notches to DXF-AAMA."""
    from . import owned_paths

    dest = _check_pattern_path_allowed(filepath)
    owned_paths.require_writable(dest)
    pieces = _extract_mesh_boundary_pieces(obj, "DXF")
    dest.write_text(export_dxf_patterns(pieces, unit=unit), encoding="utf-8")
    return {
        "filepath": str(dest), "piece_name": obj.name, "piece_count": len(pieces),
        "outline_points": sum(len(p["outline"]) for p in pieces), "unit": unit, "format": "dxf",
    }


def export_mesh_to_svg(obj, filepath, *, unit="mm"):
    """Export all 2D pattern panel islands' outer outlines, internal lines, and notches to SVG."""
    from . import owned_paths

    dest = _check_pattern_path_allowed(filepath)
    owned_paths.require_writable(dest)
    pieces = _extract_mesh_boundary_pieces(obj, "SVG")
    dest.write_text(export_svg_patterns(pieces, unit=unit), encoding="utf-8")
    return {
        "filepath": str(dest), "piece_name": obj.name, "piece_count": len(pieces),
        "outline_points": sum(len(p["outline"]) for p in pieces), "unit": unit, "format": "svg",
    }


def build_pattern_mesh_object(piece, scene, *, fabric_preset="COTTON_POPLIN", grid_step_m=0.03, offset_x=0.0):
    """Build a subdivided flat 2D pattern mesh object in Blender from a parsed piece dict."""
    import bmesh
    import bpy

    outline = piece["outline"]
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)

    bm = bmesh.new()
    verts = [bm.verts.new((float(x - min_x + offset_x), 0.0, float(y - min_y))) for x, y in outline]
    try:
        face = bm.faces.new(verts)
    except ValueError:
        bm.free()
        raise ValueError(f"Pattern piece {piece['name']!r} outline is self-intersecting or degenerate")
    bmesh.ops.triangulate(bm, faces=[face])
    max_edge = max(0.015, float(grid_step_m))
    for _ in range(3):
        long_edges = [e for e in bm.edges if e.calc_length() > max_edge * 1.45]
        if not long_edges:
            break
        bmesh.ops.subdivide_edges(bm, edges=long_edges, cuts=1, use_grid_fill=True)
    bmesh.ops.join_triangles(bm, faces=list(bm.faces))

    uv_layer = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for lp in f.loops:
            lp[uv_layer].uv = (float(lp.vert.co.x - offset_x), float(lp.vert.co.z))

    mesh = bpy.data.meshes.new(piece["name"])
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    mesh[PATTERN_META_PROP] = json.dumps({
        "source": "imported_2d_pattern", "piece_name": piece["name"], "fabric_preset": fabric_preset,
        "width_m": round(max_x - min_x, 4), "height_m": round(max_y - min_y, 4),
        "internal_lines": piece.get("internal_lines", []), "notches": piece.get("notches", []),
    })
    obj = bpy.data.objects.new(piece["name"], mesh)
    scene.collection.objects.link(obj)
    return obj


def import_pattern_file(filepath, scene, *, unit="mm", fabric_preset="COTTON_POPLIN"):
    """Import a DXF-AAMA or SVG pattern file into flat 2D pattern mesh objects in ``scene``."""
    path = _check_pattern_path_allowed(filepath)
    if not path.exists():
        raise ValueError(f"Pattern file not found: {filepath}")
    text, ext = path.read_text(encoding="utf-8", errors="replace"), path.suffix.lower()
    if ext == ".dxf":
        pieces = parse_dxf_patterns(text, unit=unit)
    elif ext == ".svg":
        pieces = parse_svg_patterns(text, unit=unit)
    else:
        raise ValueError(f"Unsupported pattern format '{ext}' (expected .dxf or .svg)")
    if not pieces:
        raise ValueError(f"No closed 2D pattern outlines found in {path.name}")

    created, cursor_x = [], 0.0
    for piece in pieces:
        obj = build_pattern_mesh_object(piece, scene, fabric_preset=fabric_preset, offset_x=cursor_x)
        xs = [p[0] for p in piece["outline"]]
        cursor_x += max(0.15, (max(xs) - min(xs)) + 0.08)
        created.append(obj)
    return {"objects": created, "piece_count": len(created), "piece_names": [o.name for o in created], "format": ext.lstrip(".")}


def extract_patterns_from_mesh(garment_obj, scene, *, body_obj=None):
    """Extract flat metric 2D pattern pieces + auto-detected 3D sewing seam pairs from any UV-seamed mesh."""
    import bmesh
    import bpy
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    if garment_obj is None or garment_obj.type != "MESH" or garment_obj.data is None:
        raise ValueError("Mesh-to-Pattern extraction requires a MESH object")

    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.verts.ensure_lookup_table()
    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        bm.free()
        raise ValueError(f"Mesh {garment_obj.name!r} has no UV map for 2D pattern extraction")

    seam_edges = set()
    for e in bm.edges:
        if e.seam:
            seam_edges.add(e.index)
        elif len(e.link_faces) == 2:
            f0, f1 = e.link_faces[0], e.link_faces[1]
            u0 = {(lp.vert.index, round(lp[uv_layer].uv.x, 4), round(lp[uv_layer].uv.y, 4)) for lp in f0.loops if lp.vert in e.verts}
            u1 = {(lp.vert.index, round(lp[uv_layer].uv.x, 4), round(lp[uv_layer].uv.y, 4)) for lp in f1.loops if lp.vert in e.verts}
            if u0 != u1:
                seam_edges.add(e.index)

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
                if e.index in seam_edges:
                    continue
                for nf in e.link_faces:
                    if nf.index not in visited:
                        visited.add(nf.index)
                        stack.append(nf)
        islands.append(comp)

    mw, face_to_island = garment_obj.matrix_world, {f.index: i for i, fs in enumerate(islands) for f in fs}
    seam_pairs = []
    for e_idx in sorted(seam_edges):
        e = bm.edges[e_idx]
        if len(e.link_faces) == 2:
            p0, p1 = mw @ e.verts[0].co, mw @ e.verts[1].co
            seam_pairs.append({
                "island_a": int(face_to_island[e.link_faces[0].index]), "island_b": int(face_to_island[e.link_faces[1].index]),
                "a_mid": [round((p0.x + p1.x) * 0.5, 5), round((p0.y + p1.y) * 0.5, 5), round((p0.z + p1.z) * 0.5, 5)],
                "length_m": round((p1 - p0).length, 5),
            })

    pen_count = 0
    if body_obj is not None and body_obj.type == "MESH" and len(body_obj.data.polygons) > 0:
        bmw = body_obj.matrix_world
        body_obj.data.calc_loop_triangles()
        bvh = BVHTree.FromPolygons([bmw @ v.co for v in body_obj.data.vertices], [tuple(t.vertices) for t in body_obj.data.loop_triangles], all_triangles=True)
        for v in bm.verts:
            p = mw @ v.co
            loc, nrm, _i, _d = bvh.find_nearest(p)
            if loc is not None and nrm.length > 1e-6 and float((p - loc).dot(nrm.normalized())) < -5e-4:
                pen_count += 1

    out_bm = bmesh.new()
    out_uv, cursor_x = out_bm.loops.layers.uv.new("UVMap"), 0.0
    for faces in islands:
        w_area, u_area = 0.0, 0.0
        for f in faces:
            w_pts, u_pts = [mw @ lp.vert.co for lp in f.loops], [lp[uv_layer].uv.copy() for lp in f.loops]
            for k in range(1, len(w_pts) - 1):
                w_area += 0.5 * (w_pts[k] - w_pts[0]).cross(w_pts[k + 1] - w_pts[0]).length
                u0, u1, u2 = u_pts[0], u_pts[k], u_pts[k + 1]
                u_area += 0.5 * abs((u1.x - u0.x) * (u2.y - u0.y) - (u1.y - u0.y) * (u2.x - u0.x))
        m_per_uv = math.sqrt(w_area / max(u_area, 1e-10)) if u_area > 1e-10 else 1.0
        uv_coords = [(lp[uv_layer].uv.x * m_per_uv, lp[uv_layer].uv.y * m_per_uv) for f in faces for lp in f.loops]
        u_min, u_max, v_min = min(p[0] for p in uv_coords), max(p[0] for p in uv_coords), min(p[1] for p in uv_coords)
        vert_map = {}
        for f in faces:
            f_verts, f_uvs = [], []
            for lp in f.loops:
                ux, uz = lp[uv_layer].uv.x * m_per_uv - u_min + cursor_x, lp[uv_layer].uv.y * m_per_uv - v_min
                key = (lp.vert.index, round(ux, 5), round(uz, 5))
                nv = vert_map.setdefault(key, out_bm.verts.new(Vector((ux, 0.0, uz))))
                f_verts.append(nv)
                f_uvs.append((ux - cursor_x, uz))
            try:
                nf = out_bm.faces.new(f_verts)
                for nlp, uv_xy in zip(nf.loops, f_uvs):
                    nlp[out_uv].uv = uv_xy
            except ValueError:
                pass
        cursor_x += max(0.12, (u_max - u_min) + 0.06)

    bm.free()
    pat_name = f"{garment_obj.name}_Patterns2D"
    pat_mesh = bpy.data.meshes.new(pat_name)
    out_bm.to_mesh(pat_mesh)
    out_bm.free()
    pat_mesh.update()
    pat_mesh[PATTERN_META_PROP] = json.dumps({"source": "extracted_from_mesh", "source_mesh": garment_obj.name, "island_count": len(islands)})
    pat_mesh[SEAM_PAIRS_PROP] = garment_obj.data[SEAM_PAIRS_PROP] = json.dumps(seam_pairs[:256])
    pat_obj = bpy.data.objects.new(pat_name, pat_mesh)
    scene.collection.objects.link(pat_obj)
    return {"pattern_object": pat_obj, "pattern_name": pat_obj.name, "island_count": len(islands), "seam_edge_count": len(seam_pairs), "body_penetrating_verts": pen_count}
