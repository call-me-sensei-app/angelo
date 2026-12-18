# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""AutoCAD DXF (.dxf) 3D & 2D CAD exporter and read-back verifier (NO_NUMPY_OK for pure writer/verifier).

Writes AC1009 (AutoCAD R12) universal ASCII DXF with LTYPE + LAYER tables, $INSUNITS & $MEASUREMENT headers,
3DFACE surfaces (preserving quads and triangulating concave n-gons), deduplicated 2D LINE projections, and
evaluated Bezier/NURBS POLYLINE curves.
"""

import os
import time

from .extra_exports_common import IdAllocator, atomic_write_and_verify, fmt_float, resolve_export_path

INSUNITS = {
    "MILLIMETERS": (4, 1000.0, 1),
    "CENTIMETERS": (5, 100.0, 1),
    "METERS": (6, 1.0, 1),
    "INCHES": (1, 1.0 / 0.0254, 0),
    "FEET": (2, 1.0 / 0.3048, 0),
}


def _project_point(pt, projection):
    x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
    if projection == "TOP_XY":
        return (x, y, 0.0)
    if projection == "FRONT_XZ":
        return (x, z, 0.0)
    if projection == "SIDE_YZ":
        return (y, z, 0.0)
    return (x, y, z)


def _edge_key(a, b):
    qa = (round(a[0], 5), round(a[1], 5), round(a[2], 5))
    qb = (round(b[0], 5), round(b[1], 5), round(b[2], 5))
    return (qa, qb) if qa <= qb else (qb, qa)


def build_dxf_text(faces, lines, polylines, layers, *, units="MILLIMETERS", projection="3D"):
    """Build ASCII AutoCAD R12 (AC1009) DXF text from plain geometry lists."""
    ins_code, _, meas_code = INSUNITS.get(units, INSUNITS["MILLIMETERS"])
    layer_alloc = IdAllocator(allow_hyphen=True)
    layer_map = {}

    def map_layer(raw):
        key = str(raw or "0")
        if key not in layer_map:
            if key == "0":
                layer_map[key] = "0"
            else:
                name = layer_alloc.alloc(key, prefix="L")
                if len(name) > 31:
                    name = layer_alloc.alloc(name[:26], prefix="L")[:31]
                layer_map[key] = name
        return layer_map[key]

    all_pts = []
    proj_faces, proj_lines, proj_polys = [], [], []
    is_2d = projection in ("TOP_XY", "FRONT_XZ", "SIDE_YZ")
    seen_2d_edges = set()

    for layer, pts in faces:
        ln = map_layer(layer)
        p = [_project_point(q, projection) for q in pts]
        if is_2d:
            # Emit deduplicated 2D LINE segments instead of overlapping zero-area 3DFACEs.
            n = len(p)
            for k in range(n):
                a, b = p[k], p[(k + 1) % n]
                ek = (ln, _edge_key(a, b))
                if ek[1][0] != ek[1][1] and ek not in seen_2d_edges:
                    seen_2d_edges.add(ek)
                    all_pts.extend((a, b))
                    proj_lines.append((ln, a, b))
        else:
            if len(p) == 3:
                p.append(p[2])
            all_pts.extend(p)
            proj_faces.append((ln, p))

    for layer, a, b in lines:
        ln = map_layer(layer)
        pa, pb = _project_point(a, projection), _project_point(b, projection)
        if is_2d:
            ek = (ln, _edge_key(pa, pb))
            if ek[1][0] == ek[1][1] or ek in seen_2d_edges:
                continue
            seen_2d_edges.add(ek)
        all_pts.extend((pa, pb))
        proj_lines.append((ln, pa, pb))

    for layer, closed, pts in polylines:
        ln = map_layer(layer)
        p = [_project_point(q, projection) for q in pts]
        if len(p) >= 2:
            all_pts.extend(p)
            proj_polys.append((ln, bool(closed), p))

    if all_pts:
        extmin = (min(p[0] for p in all_pts), min(p[1] for p in all_pts), min(p[2] for p in all_pts))
        extmax = (max(p[0] for p in all_pts), max(p[1] for p in all_pts), max(p[2] for p in all_pts))
    else:
        extmin = extmax = (0.0, 0.0, 0.0)

    out = []

    def pair(code, val):
        out.append(str(code))
        out.append(str(val))

    # HEADER
    pair(0, "SECTION"); pair(2, "HEADER")
    pair(9, "$ACADVER"); pair(1, "AC1009")
    pair(9, "$INSUNITS"); pair(70, ins_code)
    pair(9, "$MEASUREMENT"); pair(70, meas_code)
    pair(9, "$EXTMIN"); pair(10, fmt_float(extmin[0])); pair(20, fmt_float(extmin[1])); pair(30, fmt_float(extmin[2]))
    pair(9, "$EXTMAX"); pair(10, fmt_float(extmax[0])); pair(20, fmt_float(extmax[1])); pair(30, fmt_float(extmax[2]))
    pair(0, "ENDSEC")

    # TABLES (LTYPE + LAYER)
    uniq_layers, seen_l = [], set()
    for lname, aci in layers:
        ln = map_layer(lname)
        if ln not in seen_l:
            seen_l.add(ln)
            uniq_layers.append((ln, max(1, min(255, int(aci)))))
    for ln in list(layer_map.values()):
        if ln not in seen_l:
            seen_l.add(ln)
            uniq_layers.append((ln, 7))
    if not uniq_layers:
        uniq_layers.append(("0", 7))

    pair(0, "SECTION"); pair(2, "TABLES")
    pair(0, "TABLE"); pair(2, "LTYPE"); pair(70, 1)
    pair(0, "LTYPE"); pair(2, "CONTINUOUS"); pair(70, 0); pair(3, "Solid line"); pair(72, 65); pair(73, 0); pair(40, "0")
    pair(0, "ENDTAB")
    pair(0, "TABLE"); pair(2, "LAYER"); pair(70, len(uniq_layers))
    for ln, aci in uniq_layers:
        pair(0, "LAYER"); pair(2, ln); pair(70, 0); pair(62, aci); pair(6, "CONTINUOUS")
    pair(0, "ENDTAB")
    pair(0, "ENDSEC")

    # ENTITIES
    pair(0, "SECTION"); pair(2, "ENTITIES")
    for ln, pts in proj_faces:
        pair(0, "3DFACE"); pair(8, ln)
        for idx, (x, y, z) in enumerate(pts[:4]):
            pair(10 + idx, fmt_float(x)); pair(20 + idx, fmt_float(y)); pair(30 + idx, fmt_float(z))
    for ln, a, b in proj_lines:
        pair(0, "LINE"); pair(8, ln)
        pair(10, fmt_float(a[0])); pair(20, fmt_float(a[1])); pair(30, fmt_float(a[2]))
        pair(11, fmt_float(b[0])); pair(21, fmt_float(b[1])); pair(31, fmt_float(b[2]))
    for ln, closed, pts in proj_polys:
        flag = (1 if closed else 0) | (0 if is_2d else 8)
        pair(0, "POLYLINE"); pair(8, ln); pair(66, 1); pair(10, "0"); pair(20, "0"); pair(30, "0"); pair(70, flag)
        for x, y, z in pts:
            pair(0, "VERTEX"); pair(8, ln); pair(70, 0 if is_2d else 32)
            pair(10, fmt_float(x)); pair(20, fmt_float(y)); pair(30, fmt_float(z))
        pair(0, "SEQEND"); pair(8, ln)
    pair(0, "ENDSEC")
    pair(0, "EOF")
    return "\n".join(out) + "\n"


def verify_dxf_file(filepath):
    """Read back a written ``.dxf`` file and verify balanced sections, tables, polylines, layers, and EOF."""
    issues = []
    stats = {"faces": 0, "lines": 0, "polylines": 0, "layers": 0}
    try:
        with open(filepath, "r", encoding="utf-8") as fh:
            raw_lines = fh.read().splitlines()
        if len(raw_lines) < 6 or len(raw_lines) % 2 != 0:
            issues.append({"code": "dxf_pairs", "severity": "error", "message": "Malformed DXF group-code pairs"})
        else:
            pairs = [(raw_lines[i].strip(), raw_lines[i + 1].strip()) for i in range(0, len(raw_lines), 2)]
            if pairs[-1] != ("0", "EOF"):
                issues.append({"code": "dxf_no_eof", "severity": "error", "message": "Missing DXF EOF marker"})
            in_sec = in_tab = in_poly = False
            sections, tables = set(), set()
            for idx, (k, v) in enumerate(pairs):
                if k == "0" and v == "SECTION":
                    if in_sec:
                        issues.append({"code": "dxf_nested_section", "severity": "error", "message": "Unclosed SECTION"})
                    in_sec = True
                    if idx + 1 < len(pairs) and pairs[idx + 1][0] == "2":
                        sections.add(pairs[idx + 1][1])
                elif k == "0" and v == "ENDSEC":
                    if not in_sec:
                        issues.append({"code": "dxf_unmatched_endsec", "severity": "error", "message": "Stray ENDSEC"})
                    in_sec = False
                elif k == "0" and v == "TABLE":
                    in_tab = True
                    if idx + 1 < len(pairs) and pairs[idx + 1][0] == "2":
                        tables.add(pairs[idx + 1][1])
                elif k == "0" and v == "ENDTAB":
                    if not in_tab:
                        issues.append({"code": "dxf_unmatched_endtab", "severity": "error", "message": "Stray ENDTAB"})
                    in_tab = False
                elif k == "0" and v == "POLYLINE":
                    in_poly = True
                elif k == "0" and v == "SEQEND":
                    in_poly = False
            if in_sec or in_tab or in_poly:
                issues.append({"code": "dxf_unclosed_block", "severity": "error", "message": "Unclosed SECTION/TABLE/POLYLINE"})
            for req in ("HEADER", "TABLES", "ENTITIES"):
                if req not in sections:
                    issues.append({"code": "dxf_missing_section", "severity": "error", "message": f"Missing {req}"})
            for req_t in ("LTYPE", "LAYER"):
                if req_t not in tables:
                    issues.append({"code": "dxf_missing_table", "severity": "error", "message": f"Missing TABLE {req_t}"})
            stats["faces"] = sum(1 for k, v in pairs if k == "0" and v == "3DFACE")
            stats["lines"] = sum(1 for k, v in pairs if k == "0" and v == "LINE")
            stats["polylines"] = sum(1 for k, v in pairs if k == "0" and v == "POLYLINE")
            stats["layers"] = sum(1 for k, v in pairs if k == "0" and v == "LAYER")
            if stats["faces"] + stats["lines"] + stats["polylines"] == 0:
                issues.append({"code": "dxf_no_entities", "severity": "warn", "message": "DXF contains no entities"})
    except Exception as exc:
        issues.append({"code": "dxf_read_error", "severity": "error", "message": str(exc)})
    errors = sum(1 for i in issues if i["severity"] == "error")
    return {"verified": errors == 0, "verdict": "clean" if not issues else ("errors" if errors else "warnings"),
            "bytes": os.path.getsize(filepath) if os.path.isfile(filepath) else 0, "issues": issues, "stats": stats}


def _sample_curve_object(obj, eval_obj, wmat, scale):
    """Evaluate Bezier/NURBS/Poly splines into dense world-space polyline point lists."""
    from mathutils.geometry import interpolate_bezier

    polylines = []
    for spline in obj.data.splines:
        if spline.type == "BEZIER" and len(spline.bezier_points) >= 2:
            bpts = spline.bezier_points
            seg_res = max(2, int(spline.resolution_u) + 1)
            pts = []
            seg_count = len(bpts) if spline.use_cyclic_u else (len(bpts) - 1)
            for si in range(seg_count):
                p0, p1 = bpts[si], bpts[(si + 1) % len(bpts)]
                sampled = interpolate_bezier(p0.co, p0.handle_right, p1.handle_left, p1.co, seg_res)
                if si > 0:
                    sampled = sampled[1:]
                pts.extend(tuple((wmat @ q) * scale) for q in sampled)
            if spline.use_cyclic_u and len(pts) > 2:
                pts = pts[:-1]
            if len(pts) >= 2:
                polylines.append((bool(spline.use_cyclic_u), pts))
        elif spline.type == "POLY" and len(spline.points) >= 2:
            pts = [tuple((wmat @ p.co.xyz) * scale) for p in spline.points]
            polylines.append((bool(spline.use_cyclic_u), pts))
        else:
            # NURBS spline: evaluate via to_mesh() edge chains, falling back to control points.
            mesh = None
            try:
                mesh = eval_obj.to_mesh()
                if mesh and mesh.vertices and mesh.edges:
                    adj = {}
                    for e in mesh.edges:
                        u, v = int(e.vertices[0]), int(e.vertices[1])
                        adj.setdefault(u, []).append(v)
                        adj.setdefault(v, []).append(u)
                    visited_e, chains = set(), []
                    starts = [v for v, nbrs in adj.items() if len(nbrs) == 1] + list(adj.keys())
                    for st in starts:
                        for nb in adj.get(st, ()):
                            ek = (st, nb) if st < nb else (nb, st)
                            if ek in visited_e:
                                continue
                            chain = [st, nb]
                            visited_e.add(ek)
                            cur = nb
                            while True:
                                nxt = next((x for x in adj.get(cur, ()) if ((cur, x) if cur < x else (x, cur)) not in visited_e), None)
                                if nxt is None:
                                    break
                                visited_e.add((cur, nxt) if cur < nxt else (nxt, cur))
                                chain.append(nxt)
                                cur = nxt
                            closed = len(chain) > 2 and chain[0] == chain[-1]
                            if closed:
                                chain = chain[:-1]
                            chains.append((closed, [tuple((wmat @ mesh.vertices[vi].co) * scale) for vi in chain]))
                    if chains:
                        polylines.extend(chains)
                        break
            finally:
                if mesh is not None:
                    eval_obj.to_mesh_clear()
            pts = [tuple((wmat @ p.co.xyz) * scale) for p in spline.points]
            if len(pts) >= 2:
                polylines.append((bool(spline.use_cyclic_u), pts))
    return polylines


def export_dxf(window, filepath, *, selection_only=False, apply_modifiers=True, units="MILLIMETERS",
               projection="3D", entity_mode="FACES"):
    """Export meshes (3DFACE or wireframe LINE) and curves (evaluated POLYLINE) to AutoCAD R12 DXF."""
    from .engine_export_state import preserve

    filepath = resolve_export_path(filepath)
    started = time.perf_counter()
    if units not in INSUNITS:
        raise ValueError(f"Unsupported DXF units: {units}")

    with preserve(window, object_mode=True) as context:
        scene, layer = context.scene, context.view_layer
        unit_factor = float(scene.unit_settings.scale_length if scene.unit_settings.system != "NONE" else 1.0)
        scale = INSUNITS[units][1] * unit_factor
        depsgraph = context.evaluated_depsgraph_get()
        selected = set(getattr(context, "selected_objects", None) or ())

        faces, lines_out, polylines, layers = [], [], [], []
        aci_cycle = (7, 1, 3, 5, 2, 4, 6)

        for idx, obj in enumerate(scene.objects):
            if not obj.visible_get(view_layer=layer) or (selection_only and obj not in selected):
                continue
            wmat = obj.matrix_world
            if obj.type == "MESH":
                layers.append((obj.name, aci_cycle[idx % len(aci_cycle)]))
                eval_obj = obj.evaluated_get(depsgraph) if apply_modifiers else obj
                mesh = eval_obj.to_mesh() if apply_modifiers else obj.data
                try:
                    pts = [tuple((wmat @ v.co) * scale) for v in mesh.vertices]
                    if entity_mode == "WIREFRAME" or not mesh.polygons:
                        for e in mesh.edges:
                            lines_out.append((obj.name, pts[e.vertices[0]], pts[e.vertices[1]]))
                    else:
                        has_ngons = any(len(p.vertices) > 4 for p in mesh.polygons)
                        ngon_tris = {}
                        if has_ngons:
                            mesh.calc_loop_triangles()
                            for lt in mesh.loop_triangles:
                                ngon_tris.setdefault(lt.polygon_index, []).append(lt.vertices)
                        for poly in mesh.polygons:
                            n = len(poly.vertices)
                            if n in (3, 4):
                                faces.append((obj.name, [pts[vi] for vi in poly.vertices]))
                            elif n > 4:
                                for tv in ngon_tris.get(poly.index, ()):
                                    faces.append((obj.name, [pts[tv[0]], pts[tv[1]], pts[tv[2]]]))
                finally:
                    if apply_modifiers:
                        eval_obj.to_mesh_clear()
            elif obj.type == "CURVE":
                layers.append((obj.name, aci_cycle[idx % len(aci_cycle)]))
                eval_obj = obj.evaluated_get(depsgraph)
                for closed, spts in _sample_curve_object(obj, eval_obj, wmat, scale):
                    polylines.append((obj.name, closed, spts))

        if not faces and not lines_out and not polylines:
            raise ValueError("No visible meshes or curves to export as DXF.")
        text = build_dxf_text(faces, lines_out, polylines, layers, units=units, projection=projection)

        def _write(path):
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)

        readback, size = atomic_write_and_verify(filepath, _write, verify_dxf_file, label="DXF")

    return {
        "format": "DXF", "verified": readback["verified"], "verdict": readback["verdict"],
        "bytes": size, "export_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "readback": readback, "stats": readback["stats"],
    }
