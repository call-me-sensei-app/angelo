# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Architect Live Section Pochè, Scaled 2D Vector SVG/DXF/PDF Plans & Elevations, BOM CSV, GIS/OSM Site & Kelvin/IES Lights."""

import csv
import io
import json
import math
from pathlib import Path
from xml.sax.saxutils import escape as _xml_esc

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np

from .action_budget import _update_stage
from .arch_drawing_site_gis import (
    build_buildings_object as _build_buildings_object,
    extract_gis_for_op as _extract_gis_for_op,
    materialize_road_ribbons as _materialize_road_ribbons,
    materialize_site_points as _materialize_site_points,
    resolve_gis_source as _resolve_gis_source,
)
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path, safe_filename

MAX_GEOJSON_BYTES = 25 * 1024 * 1024


def _csv_safe(val):
    s = str(val)
    return "'" + s if s and s[0] in ("=", "+", "-", "@", "\t", "\r") else s


def _kelvin_to_rgb(kelvin):
    """Tanner Helland Planckian blackbody locus approximation (1800K..12000K) -> linear RGB."""
    t = max(10.0, min(400.0, float(kelvin) / 100.0))
    r = 1.0 if t <= 66.0 else max(0.0, min(1.0, (329.698727446 * ((t - 60.0) ** -0.1332047592)) / 255.0))
    if t <= 66.0:
        g = max(0.0, min(1.0, (99.4708025861 * math.log(t) - 161.1195681661) / 255.0))
    else:
        g = max(0.0, min(1.0, (288.1221695283 * ((t - 60.0) ** -0.0755148492)) / 255.0))
    if t >= 66.0:
        b = 1.0
    elif t <= 19.0:
        b = 0.0
    else:
        b = max(0.0, min(1.0, (138.5177312231 * math.log(t - 10.0) - 305.0447927307) / 255.0))
    return (r ** 2.2, g ** 2.2, b ** 2.2)


def _slice_scene_segments(objs, view_type, cut_h):
    """Exact mesh-plane intersection segments for floor plans/sections or edge projection for elevations."""
    segs = []
    plane_co, plane_no = Vector((0.0, 0.0, cut_h)), Vector((0.0, 0.0, 1.0))
    if view_type == "SECTION_X":
        plane_co, plane_no = Vector((cut_h, 0.0, 0.0)), Vector((1.0, 0.0, 0.0))
    elif view_type == "SECTION_Y":
        plane_co, plane_no = Vector((0.0, cut_h, 0.0)), Vector((0.0, 1.0, 0.0))

    def _proj(pt):
        if view_type == "FLOOR_PLAN":
            return (pt.x, pt.y)
        if view_type in {"SECTION_Y", "ELEVATION_FRONT"}:
            return (pt.x, pt.z)
        return (pt.y, pt.z)

    for o in objs:
        if o.type != "MESH" or o.data is None:
            continue
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.transform(bm, matrix=o.matrix_world, verts=bm.verts)
        if view_type.startswith("ELEVATION"):
            for e in bm.edges:
                if e.is_boundary or len(e.link_faces) != 2 or e.calc_face_angle(0.0) > 0.35:
                    a, b = _proj(e.verts[0].co), _proj(e.verts[1].co)
                    if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-4:
                        segs.append((a, b))
        else:
            for f in bm.faces:
                hits = []
                for e in f.edges:
                    p0, p1 = e.verts[0].co, e.verts[1].co
                    d0, d1 = (p0 - plane_co).dot(plane_no), (p1 - plane_co).dot(plane_no)
                    if (d0 <= 0.0 <= d1) or (d1 <= 0.0 <= d0):
                        denom = d0 - d1
                        if abs(denom) > 1e-8:
                            hits.append(p0.lerp(p1, d0 / denom))
                if len(hits) >= 2:
                    a, b = _proj(hits[0]), _proj(hits[1])
                    if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-4:
                        segs.append((a, b))
        bm.free()
    return segs


def _render_vector_svg(segs, title, scale_denom):
    if not segs:
        segs = [((0.0, 0.0), (1.0, 0.0))]
    xs, ys = [p[0] for s in segs for p in s], [p[1] for s in segs for p in s]
    mnx, mxx, mny, mxy = min(xs) - 0.5, max(xs) + 0.5, min(ys) - 0.5, max(ys) + 0.5
    sc = 1000.0 / float(max(1, scale_denom))
    w_mm, h_mm = max(1.0, mxx - mnx) * sc + 20.0, max(1.0, mxy - mny) * sc + 30.0
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w_mm:.1f}mm" height="{h_mm:.1f}mm" viewBox="0 0 {w_mm:.1f} {h_mm:.1f}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<g stroke="#111111" stroke-width="0.35" stroke-linecap="round">',
    ]
    for (x0, y0), (x1, y1) in segs:
        lines.append(
            f'<line x1="{10.0 + (x0 - mnx) * sc:.2f}" y1="{10.0 + (mxy - y0) * sc:.2f}" '
            f'x2="{10.0 + (x1 - mnx) * sc:.2f}" y2="{10.0 + (mxy - y1) * sc:.2f}"/>'
        )
    lines.append("</g>")
    lines.append(f'<text x="10" y="{h_mm - 8:.1f}" font-family="sans-serif" font-size="4.5" fill="#222">{_xml_esc(str(title))}  |  SCALE 1:{scale_denom}  |  ANGELO BIM</text>')
    lines.append("</svg>\n")
    return "\n".join(lines)


def _render_vector_dxf(segs):
    out = ["0", "SECTION", "2", "ENTITIES"]
    for (x0, y0), (x1, y1) in segs:
        out.extend(["0", "LINE", "8", "A-WALL-CUT", "10", f"{x0:.5f}", "20", f"{y0:.5f}", "30", "0.0",
                    "11", f"{x1:.5f}", "21", f"{y1:.5f}", "31", "0.0"])
    out.extend(["0", "ENDSEC", "0", "EOF", ""])
    return "\n".join(out)


def _render_vector_pdf(segs, title, scale_denom):
    if not segs:
        segs = [((0.0, 0.0), (1.0, 0.0))]
    xs, ys = [p[0] for s in segs for p in s], [p[1] for s in segs for p in s]
    mnx, mxx, mny, mxy = min(xs) - 0.5, max(xs) + 0.5, min(ys) - 0.5, max(ys) + 0.5
    pt_per_m = (1000.0 / float(max(1, scale_denom))) * 2.83464567
    pw, ph = max(240.0, (mxx - mnx) * pt_per_m + 72.0), max(200.0, (mxy - mny) * pt_per_m + 90.0)
    stream_lines = ["0.8 w 0.05 0.05 0.05 RG"]
    for (x0, y0), (x1, y1) in segs:
        stream_lines.append(
            f"{36.0 + (x0 - mnx) * pt_per_m:.2f} {48.0 + (y0 - mny) * pt_per_m:.2f} m "
            f"{36.0 + (x1 - mnx) * pt_per_m:.2f} {48.0 + (y1 - mny) * pt_per_m:.2f} l S"
        )
    safe_t = str(title).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").replace("\r", " ").replace("\n", " ")
    stream_lines.append(f"BT /F1 10 Tf 36 22 Td ({safe_t}  SCALE 1:{scale_denom}  ANGELO BIM) Tj ET")
    sbytes = ("\n".join(stream_lines) + "\n").encode("latin-1", errors="replace")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        f"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {pw:.1f} {ph:.1f}] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >> endobj\n".encode("ascii"),
        f"4 0 obj << /Length {len(sbytes)} >> stream\n".encode("ascii") + sbytes + b"endstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    buf, offs = bytearray(b"%PDF-1.4\n"), []
    for ob in objs:
        offs.append(len(buf))
        buf.extend(ob)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for o in offs:
        buf.extend(f"{o:010d} 00000 n \n".encode("ascii"))
    buf.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return bytes(buf)


def materialize_section_cut_poche(scene, objs, cut_h):
    """Create a live Boolean section cutter plane + solid dark pochè cut material on target architecture."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.0, 0.0, cut_h + 25.0)) @ Matrix.Diagonal((200.0, 200.0, 50.0, 1.0)))
    cme = bpy.data.meshes.new("Angelo_SectionCutter_Mesh")
    bm.to_mesh(cme)
    bm.free()
    cutter = bpy.data.objects.new("Angelo_SectionCutter", cme)
    cutter.display_type = "WIRE"
    cutter.hide_render = True
    scene.collection.objects.link(cutter)

    poche_mat = bpy.data.materials.get("Angelo_PocheFill") or bpy.data.materials.new("Angelo_PocheFill")
    poche_mat.use_nodes = True
    bsdf = next((n for n in poche_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.04, 0.04, 0.05, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.95
    if poche_mat.name not in cutter.data.materials:
        cutter.data.materials.append(poche_mat)

    sliced = []
    for o in objs:
        if o.type == "MESH" and o != cutter:
            md = o.modifiers.new("Angelo_SectionCut", "BOOLEAN")
            md.operation = "DIFFERENCE"
            md.solver = "EXACT"
            md.object = cutter
            sliced.append(o.name)
    return {"operation": "SECTION_CUT_POCHE", "cutter_object": cutter.name, "poche_material": poche_mat.name, "sliced_objects": sliced}


def apply_arch_2d_drawing(context, operation):
    """Execute Live Section Cut w/ Pochè, Scaled 2D Vector SVG/DXF/PDF Export, or BOM Quantity Takeoff."""
    p = operation["parameters"]
    op = p["operation"]
    scene = context.scene
    staged = hasattr(context, "track_id") and hasattr(context, "extras")
    from .scene_checkpoint_ops import _merged_scene_objects
    raw_targets = list(p.get("target_objects") or ())
    if raw_targets:
        ctx_objs = getattr(context, "objects", {})
        ctx_aliases = getattr(context, "aliases", {})
        objs = []
        missing = []
        for h in raw_targets:
            o = ctx_objs.get(h) or ctx_aliases.get(h) or scene.objects.get(h)
            if o is None:
                missing.append(str(h))
            else:
                objs.append(o)
        if missing:
            raise RefusalError(
                f"arch_2d_drawing {op}: target_objects not found: {', '.join(missing)}",
                code="STALE_DEPENDENCY",
            )
    else:
        objs = [o for o in _merged_scene_objects(scene).values() if o.type == "MESH" and not o.hide_viewport]

    if op == "SECTION_CUT_POCHE":
        if staged:
            context.extras.setdefault("v300_arch_sections", []).append({"params": dict(p), "targets": [o.name for o in objs]})
            _update_stage(context)
            return {"planned": True, "operation": op, "cut_height_m": float(p["cut_height_m"])}
        res = materialize_section_cut_poche(scene, objs, float(p["cut_height_m"]))
        _update_stage(context)
        return res

    if op == "BOM_QUANTITY_TAKEOFF":
        rows, tot_area, tot_vol = [], 0.0, 0.0
        for o in objs:
            if o.type != "MESH" or o.data is None:
                continue
            bm = bmesh.new()
            bm.from_mesh(o.data)
            bmesh.ops.transform(bm, matrix=o.matrix_world, verts=bm.verts)
            area = sum(f.calc_area() for f in bm.faces)
            vol = abs(float(bm.calc_volume(signed=True)))
            bm.free()
            tot_area += area
            tot_vol += vol
            rows.append({
                "name": o.name, "ifc_class": str(o.get("angelo_ifc_class", "IFCBUILDINGELEMENTPROXY")),
                "storey": str(o.get("angelo_bim_storey", "Level_01")),
                "surface_area_m2": round(area, 3), "volume_m3": round(vol, 3),
                "u_value": float(o.get("angelo_bim_u_value", 0.28)),
                "fire_rating": str(o.get("angelo_bim_fire_rating", "REI_60")),
            })
        csv_buf = io.StringIO()
        w = csv.DictWriter(csv_buf, fieldnames=["name", "ifc_class", "storey", "surface_area_m2", "volume_m3", "u_value", "fire_rating"])
        w.writeheader()
        for r in rows:
            w.writerow({k: (_csv_safe(v) if isinstance(v, str) else v) for k, v in r.items()})
        saved = None
        if p.get("output_dir"):
            stem = safe_filename(p["drawing_title"], fallback="drawing")
            fp = require_write_path(Path(p["output_dir"]) / f"{stem}_BOM.csv")
            if staged:
                context.extras.setdefault("v300_file_writes", []).append((str(fp), csv_buf.getvalue()))
            else:
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(csv_buf.getvalue(), encoding="utf-8")
            saved = str(fp)
        _update_stage(context)
        return {"operation": op, "item_count": len(rows), "total_area_m2": round(tot_area, 3),
                "total_volume_m3": round(tot_vol, 3), "csv_path": saved, "rows": rows[:64]}

    segs = _slice_scene_segments(objs, p["view_type"], float(p["cut_height_m"]))
    fmt, out_files = p["export_format"], {}
    if p.get("output_dir"):
        od = require_write_path(p["output_dir"])
        title, sc = p["drawing_title"], int(p["scale_denom"])
        stem = safe_filename(title, fallback="drawing")
        want = ("SVG", "DXF", "PDF") if fmt == "ALL" else (fmt,)
        for fkind in want:
            fp = require_write_path(od / f"{stem}.{fkind.lower()}")
            payload = (_render_vector_svg(segs, title, sc) if fkind == "SVG"
                       else _render_vector_dxf(segs) if fkind == "DXF"
                       else _render_vector_pdf(segs, title, sc))
            if staged:
                context.extras.setdefault("v300_file_writes", []).append((str(fp), payload))
            else:
                fp.parent.mkdir(parents=True, exist_ok=True)
                if isinstance(payload, bytes):
                    fp.write_bytes(payload)
                else:
                    fp.write_text(payload, encoding="utf-8")
            out_files[fkind] = str(fp)
    _update_stage(context)
    return {"operation": op, "view_type": p["view_type"], "segment_count": len(segs), "files": out_files}


def materialize_arch_site_context(scene, p, *, controller=None):
    """Build GIS/GeoPackage/GeoJSON/KML/GPX site massing context OR install calibrated Kelvin/Lumen/IES luminaire."""
    op, created = p["operation"], []
    if op == "INSTALL_PHOTOMETRIC_LIGHT":
        ld = bpy.data.lights.new(f"{p['light_name']}_Data", type="SPOT" if p["ies_preset"] != "PENDANT_DIFFUSE" else "POINT")
        rgb = _kelvin_to_rgb(float(p["kelvin"]))
        ld.color = rgb
        ld.energy = float(p["lumens"]) / 68.0
        if ld.type == "SPOT":
            ld.spot_size = math.radians(float(p["beam_deg"]))
            ld.spot_blend = 0.35 if p["ies_preset"] == "DOWNLIGHT_WIDE" else 0.15
        ld["angelo_kelvin"], ld["angelo_lumens"], ld["angelo_ies_preset"] = float(p["kelvin"]), float(p["lumens"]), p["ies_preset"]
        lo = bpy.data.objects.new(p["light_name"], ld)
        lo.location = tuple(float(x) for x in p["light_pos"])
        scene.collection.objects.link(lo)
        created.append(lo)
        return created, {"light": lo.name, "watts": round(ld.energy, 2), "rgb": [round(c, 3) for c in rgb]}

    if op == "INSPECT_GIS_FILE":
        from . import gis_geopackage
        data, display_name, _sha, _fallback = _resolve_gis_source(p, controller=controller)
        try:
            summary = gis_geopackage.inspect_gis_bytes(
                data,
                display_name,
                layer=p.get("layer"),
                max_features=min(int(p.get("max_features", 250)), 250),
                offset=int(p.get("offset", 0) or 0),
                bbox=p.get("bbox"),
            )
        except gis_geopackage.GISError as err:
            raise RefusalError(str(err), code="VALIDATION") from err
        return [], summary

    buildings, roads, points, gis_meta = [], [], [], {}
    if op in ("IMPORT_GEOJSON_SITE", "IMPORT_GIS_SITE"):
        extracted, _sha = _extract_gis_for_op(p, controller=controller)
        buildings = extracted["buildings"]
        if p.get("include_roads", True):
            roads = extracted["roads"]
        points = extracted["points"]
        if not buildings and not roads and not points:
            raise RefusalError("GIS file contained no importable features for the selected layer/bbox", code="VALIDATION")
        gis_meta = {
            "gis_format": extracted["format"],
            "layers_used": extracted["layers_used"],
            "srid": extracted["srid"],
            "crs": extracted["crs"],
            "origin": extracted["origin"],
            "road_count": len(roads),
            "point_count": len(points),
            "total_features": extracted["total_features"],
            "returned_features": extracted["returned_features"],
            "truncated": extracted["truncated"],
            "next_offset": extracted["next_offset"],
            "skipped_by_type": extracted["skipped_by_type"],
            "wal_mode_detected": extracted["wal_mode_detected"],
        }
        if extracted.get("crs_assumed"):
            gis_meta["crs_assumed"] = extracted["crs_assumed"]
        if extracted.get("wal_notice"):
            gis_meta["wal_notice"] = extracted["wal_notice"]
    elif op == "PROCEDURAL_URBAN_BLOCK":
        rng = np.random.default_rng(int(p["seed"]))
        rad = float(p["site_radius_m"])
        for _ in range(int(p["building_count"])):
            ang, dist = float(rng.uniform(0.0, 2.0 * math.pi)), float(rng.uniform(rad * 0.25, rad * 0.9))
            cx, cy = math.cos(ang) * dist, math.sin(ang) * dist
            bw, bd, bh = float(rng.uniform(8.0, 22.0)), float(rng.uniform(8.0, 20.0)), float(rng.uniform(6.0, 36.0))
            buildings.append({
                "ring": [(cx - bw * 0.5, cy - bd * 0.5), (cx + bw * 0.5, cy - bd * 0.5),
                         (cx + bw * 0.5, cy + bd * 0.5), (cx - bw * 0.5, cy + bd * 0.5)],
                "holes": [],
                "height_m": bh,
                "base_z_m": 0.0,
                "layer": "procedural",
            })
    else:
        raise RefusalError(f"Unsupported arch_site_context operation: {op}", code="VALIDATION")

    building_objs = []
    imported_buildings = 0
    holes_preserved = 0
    skipped_invalid = 0
    if buildings:
        by_layer = {}
        for bld in buildings:
            by_layer.setdefault(str(bld.get("layer") or "site"), []).append(bld)
        multi = len(by_layer) > 1
        for idx_l, (lname, layer_blds) in enumerate(by_layer.items()):
            obj_name = "Angelo_SiteContext" if (not multi or idx_l == 0) else f"Angelo_GIS_{safe_filename(lname, fallback='layer')}"
            ob, imp_n, hole_n, skip_n = _build_buildings_object(
                scene, obj_name, layer_blds, gis_meta=gis_meta or None, layer_name=lname if gis_meta else None,
            )
            imported_buildings += imp_n
            holes_preserved += hole_n
            skipped_invalid += skip_n
            if ob is not None:
                building_objs.append(ob)
                created.append(ob)

    road_ob = _materialize_road_ribbons(scene, roads) if roads else None
    if road_ob is not None:
        created.append(road_ob)
    pt_ob = _materialize_site_points(scene, points) if points else None
    if pt_ob is not None:
        created.append(pt_ob)
    if op in ("IMPORT_GEOJSON_SITE", "IMPORT_GIS_SITE") and not created:
        raise RefusalError("GIS features were all degenerate and produced no valid 3D geometry", code="VALIDATION")

    primary_name = building_objs[0].name if building_objs else (created[0].name if created else None)
    meta = {
        "object": primary_name,
        "building_objects": [o.name for o in building_objs],
        "building_count": imported_buildings,
        "imported_buildings": imported_buildings,
        "holes_preserved": holes_preserved,
        "skipped_invalid": skipped_invalid,
        **gis_meta,
    }
    if road_ob is not None:
        meta["roads_object"] = road_ob.name
    if pt_ob is not None:
        meta["points_object"] = pt_ob.name
    return created, meta


def apply_arch_site_context(context, operation):
    p = operation["parameters"]
    controller = getattr(context, "controller", None)
    op = p.get("operation")
    if op == "INSPECT_GIS_FILE":
        _, meta = materialize_arch_site_context(getattr(context, "scene", None), p, controller=controller)
        _update_stage(context)
        return {"operation": "INSPECT_GIS_FILE", **meta}
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        queued = dict(p)
        stage_meta = {"planned": True, "operation": op}
        if op in ("IMPORT_GEOJSON_SITE", "IMPORT_GIS_SITE"):
            # Validate source, parse GIS, and bind immutable SHA-256 at staging time before commit.
            extracted, sha = _extract_gis_for_op(queued, controller=controller)
            if not extracted["buildings"] and not (queued.get("include_roads", True) and extracted["roads"]) and not extracted["points"]:
                raise RefusalError("GIS file contained no importable features for the selected layer/bbox", code="VALIDATION")
            queued["_source_sha256"] = sha
            stage_meta.update({
                "building_count": len(extracted["buildings"]),
                "holes_count": extracted["holes_count"],
                "road_count": len(extracted["roads"]) if queued.get("include_roads", True) else 0,
                "point_count": len(extracted["points"]),
                "crs": extracted["crs"],
                "origin": extracted["origin"],
                "truncated": extracted["truncated"],
                "next_offset": extracted["next_offset"],
                "skipped_by_type": extracted["skipped_by_type"],
            })
        context.extras.setdefault("v300_arch_site", []).append(queued)
        _update_stage(context)
        return stage_meta
    created, meta = materialize_arch_site_context(context.scene, p, controller=controller)
    _update_stage(context)
    return {"operation": op, "created": [o.name for o in created], **meta}
