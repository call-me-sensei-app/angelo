# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python GIS reader for GeoPackage (.gpkg), GeoJSON (.geojson), KML (.kml), and GPX (.gpx) (NO_NUMPY_OK).

Stdlib only (no bpy or third-party GIS libs). Re-exports constants, CRS/WKT helpers (``gis_crs``), GPB/WKB
parser (``gis_wkb``), hardened SQLite reader (``gis_sqlite``), GeoJSON/KML/GPX readers (``gis_text_formats``),
and bounded JSON/context-folder reader (``gis_reference``).
"""

import math
from pathlib import Path

from .gis_crs import (  # noqa: F401
    GIS_SUFFIXES,
    GIS_TEXT_SUFFIXES,
    GISError,
    MAX_FEATURES_INSPECT,
    MAX_FEATURES_SITE,
    MAX_GPKG_BYTES,
    MAX_LAYERS,
    MAX_REFERENCE_CHARS,
    MAX_TEXT_GIS_BYTES,
    MAX_TOTAL_ATTR_BYTES,
    MAX_TOTAL_VERTICES,
    MAX_VERTICES_PER_GEOM,
    MAX_WKB_DEPTH,
    MAX_XML_DEPTH,
    MAX_XML_ELEMENTS,
    SQLITE_DEADLINE_S,
    SQLITE_MAGIC,
    SQLITE_STEP_LIMIT,
    UnsupportedGeometryError,
    _ANGULAR_UNIT_TOKENS,
    _GEOGRAPHIC_SRIDS,
    _GPB_ENVELOPE_BYTES,
    _HEIGHT_FIELDS,
    _LEVEL_FIELDS,
    _NAME_FIELDS,
    _OS_SYMLINK_ROOTS,
    _WEB_MERCATOR_SRIDS,
    _WIDTH_FIELDS,
    _WKB_NAMES,
    _WKB_UNSUPPORTED_NAMES,
    _allocate_layer_budgets,
    _boxes_intersect,
    _crs_key,
    _crs_metadata,
    _detect_format,
    _extract_proj_linear_unit,
    _geom_bounds,
    _geom_in_bbox,
    _is_geojson_bytes,
    _iter_coords,
    _json_safe,
    _normalize_bbox,
    _read_bounded_file,
    _record_skip,
    _reject_symlinks,
    _sample_coords,
    _wkt_parse_node,
    _wkt_unit_from_node,
    is_gis_path,
    read_gis_file_verified,
)
from .gis_reference import (  # noqa: F401
    _CONTEXT_GIS_CACHE,
    _format_bounded_json,
    _slice_utf8,
    read_context_folder_gis as _read_context_folder_gis_impl,
)
from .gis_sqlite import _gpkg_uses_wal, _open_readonly_gpkg, _quote_ident, _read_gpkg  # noqa: F401
from .gis_text_formats import (  # noqa: F401
    _kml_geom,
    _parse_kml_coords,
    _read_geojson,
    _read_gpx,
    _read_kml,
    _safe_xml_root,
    _xml_local,
)
from .gis_wkb import _parse_wkb_geom, parse_gpkg_geometry, parse_gpkg_geometry_with_srid  # noqa: F401


def load_gis_bytes(data, name, *, layer=None, max_features=MAX_FEATURES_SITE, offset=0, bbox=None, fallback_path=None):
    fmt = _detect_format(name, data)
    if fmt == "geopackage":
        return _read_gpkg(data, layer=layer, max_features=max_features, offset=offset, bbox=bbox, fallback_path=fallback_path)
    if fmt == "geojson":
        return _read_geojson(data, layer=layer, max_features=max_features, offset=offset, bbox=bbox)
    if fmt == "kml":
        return _read_kml(data, layer=layer, max_features=max_features, offset=offset, bbox=bbox)
    return _read_gpx(data, layer=layer, max_features=max_features, offset=offset, bbox=bbox)


def load_gis_path(path, *, layer=None, max_features=MAX_FEATURES_SITE, offset=0, bbox=None):
    fmt = _detect_format(path)
    data = _read_bounded_file(path, fmt)
    return load_gis_bytes(data, Path(path).name, layer=layer, max_features=max_features, offset=offset, bbox=bbox, fallback_path=path)


def _resolve_unknown_crs(features):
    """If CRS metadata is unknown (SRID<=0/missing WKT), infer planar meters if coordinates exceed lon/lat bounds."""
    unknown_feats = [
        f for f in features
        if f.get("geometry") is not None and isinstance(f.get("crs"), dict) and f["crs"].get("crs_unknown")
    ]
    if not unknown_feats:
        return None
    exceeds_geo = False
    for feat in unknown_feats:
        gb, _ = _geom_bounds(feat.get("geometry"))
        if gb and (abs(gb[0]) > 180.0 or abs(gb[2]) > 180.0 or abs(gb[1]) > 90.0 or abs(gb[3]) > 90.0):
            exceeds_geo = True
            break
    assumed = "planar_meters" if exceeds_geo else "wgs84_geographic"
    for feat in unknown_feats:
        crs = dict(feat["crs"])
        crs["is_geographic"] = not exceeds_geo
        crs["unit_scale_m"] = 1.0
        crs["unit_name"] = "metre (assumed)" if exceeds_geo else "degree (assumed)"
        crs["crs_assumed"] = assumed
        feat["crs"] = crs
    return assumed


def _validate_single_crs(features, *, allow_mixed=False):
    if allow_mixed:
        return
    seen = {}
    for feat in features:
        if feat.get("geometry") is None:
            continue
        crs = feat.get("crs") or {}
        key = _crs_key(crs)
        if key is None:
            continue
        seen.setdefault(key, (feat["layer"], crs.get("crs") or f"SRID:{crs.get('srid')}"))
    if len(seen) > 1:
        desc = ", ".join(f"{lname} ({clabel})" for lname, clabel in seen.values())
        raise GISError(
            f"GIS file contains multiple layers with incompatible coordinate systems ({desc}); "
            "specify layer='<name>' to import one CRS at a time."
        )


def _choose_origin(features, explicit_origin=None):
    if explicit_origin is not None and len(explicit_origin) >= 2:
        ox, oy = float(explicit_origin[0]), float(explicit_origin[1])
        if math.isfinite(ox) and math.isfinite(oy):
            return (ox, oy)
    minx = miny = float("inf")
    maxx = maxy = float("-inf")
    for feat in features:
        gb, _ = _geom_bounds(feat.get("geometry"))
        if gb:
            minx, maxx = min(minx, gb[0]), max(maxx, gb[2])
            miny, maxy = min(miny, gb[1]), max(maxy, gb[3])
    if not (math.isfinite(minx) and math.isfinite(miny)):
        return (0.0, 0.0)
    return ((minx + maxx) * 0.5, (miny + maxy) * 0.5)


def _project_pt(coord, origin, crs):
    x, y = float(coord[0]), float(coord[1])
    z = float(coord[2]) if len(coord) >= 3 and math.isfinite(float(coord[2])) else 0.0
    if crs.get("is_web_mercator"):
        lat = 2.0 * math.atan(math.exp(max(-20037508.34, min(20037508.34, origin[1])) / 6378137.0)) - (math.pi * 0.5)
        ground_scale = max(0.05, math.cos(lat))
        return ((x - origin[0]) * ground_scale, (y - origin[1]) * ground_scale, z)
    if crs.get("is_geographic", True):
        cos_lat = math.cos(math.radians(origin[1]))
        return ((x - origin[0]) * 111320.0 * cos_lat, (y - origin[1]) * 110540.0, z)
    scale = float(crs.get("unit_scale_m", 1.0))
    return ((x - origin[0]) * scale, (y - origin[1]) * scale, z * scale)


def _infer_height(props, height_field, default_height_m):
    if height_field and height_field in props:
        try:
            val = float(str(props[height_field]).replace("m", "").strip())
            if math.isfinite(val) and val > 0:
                return max(0.5, min(1000.0, val))
        except (TypeError, ValueError):
            pass
    lowered = {k.lower(): v for k, v in (props or {}).items()}
    for key in _HEIGHT_FIELDS:
        if key in lowered:
            try:
                val = float(str(lowered[key]).replace("m", "").strip())
                if math.isfinite(val) and val > 0:
                    return max(0.5, min(1000.0, val))
            except (TypeError, ValueError):
                pass
    for key in _LEVEL_FIELDS:
        if key in lowered:
            try:
                lv = float(lowered[key])
                if math.isfinite(lv) and lv > 0:
                    return max(0.5, min(1000.0, lv * 3.2))
            except (TypeError, ValueError):
                pass
    return max(0.5, min(1000.0, float(default_height_m)))


def _infer_road_width(props, default_width_m):
    lowered = {k.lower(): v for k, v in (props or {}).items()}
    for key in _WIDTH_FIELDS:
        if key in lowered:
            try:
                val = float(str(lowered[key]).replace("m", "").strip())
                if math.isfinite(val) and val > 0:
                    return max(0.5, min(60.0, val * 3.2 if key == "lanes" else val))
            except (TypeError, ValueError):
                pass
    return max(0.5, min(60.0, float(default_width_m)))


def _feature_name(props, fallback):
    lowered = {k.lower(): v for k, v in (props or {}).items()}
    for key in _NAME_FIELDS:
        if key in lowered and str(lowered[key]).strip():
            return str(lowered[key]).strip()[:64]
    return fallback


def _flatten_geoms(geom):
    if not isinstance(geom, dict):
        return []
    if geom.get("type") == "GeometryCollection":
        out = []
        for sub in geom.get("geometries") or ():
            out.extend(_flatten_geoms(sub))
        return out
    return [geom]


def _clean_ring(ring_pts):
    pts = []
    for p in ring_pts:
        xy = (p[0], p[1])
        if not pts or math.hypot(xy[0] - pts[-1][0], xy[1] - pts[-1][1]) > 1e-6:
            pts.append(xy)
    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-6:
        pts = pts[:-1]
    return pts


def _extract_from_loaded(
    loaded, *, height_field=None, default_height_m=12.0, road_width_m=6.0, origin=None, allow_mixed_crs=False,
):
    feats = loaded["features"]
    crs_assumed = _resolve_unknown_crs(feats)
    _validate_single_crs(feats, allow_mixed=allow_mixed_crs)
    ref_origin = _choose_origin(feats, explicit_origin=origin)
    buildings, roads, points, layers_used = [], [], [], []
    primary_crs = next((f["crs"] for f in feats if f.get("geometry") is not None), None) or (
        feats[0]["crs"] if feats else (loaded["layers"][0] if loaded["layers"] else {})
    )
    holes_count = 0

    for idx, feat in enumerate(feats):
        lname = feat["layer"]
        if lname not in layers_used:
            layers_used.append(lname)
        props = feat.get("properties") or {}
        crs = feat.get("crs") or primary_crs
        fname = _feature_name(props, f"{lname}_{idx + 1}")
        for g in _flatten_geoms(feat.get("geometry")):
            gtype, coords = g.get("type"), g.get("coordinates")
            polys = [coords] if (gtype == "Polygon" and coords) else (list(coords) if (gtype == "MultiPolygon" and coords) else ())
            for poly in polys:
                if not poly or len(poly[0]) < 3:
                    continue
                proj_outer = [_project_pt(c, ref_origin, crs) for c in poly[0]]
                ring = _clean_ring(proj_outer)
                if len(ring) >= 3:
                    holes = []
                    for hole_raw in poly[1:]:
                        if len(hole_raw) >= 3:
                            h_ring = _clean_ring([_project_pt(c, ref_origin, crs) for c in hole_raw])
                            if len(h_ring) >= 3:
                                holes.append(h_ring)
                    holes_count += len(holes)
                    base_z = sum(p[2] for p in proj_outer) / len(proj_outer)
                    buildings.append({
                        "ring": ring, "holes": holes, "height_m": _infer_height(props, height_field, default_height_m),
                        "base_z_m": base_z, "layer": lname, "name": fname, "properties": props,
                    })
            lines = [coords] if (gtype == "LineString" and coords) else (list(coords) if (gtype == "MultiLineString" and coords) else ())
            for line in lines:
                proj_line = [_project_pt(c, ref_origin, crs) for c in line]
                if len(proj_line) >= 2:
                    roads.append({
                        "points": proj_line, "width_m": _infer_road_width(props, road_width_m),
                        "layer": lname, "name": fname, "properties": props,
                    })
            pts = [coords] if (gtype == "Point" and coords) else (list(coords) if (gtype == "MultiPoint" and coords) else ())
            for pt in pts:
                points.append({"pos": _project_pt(pt, ref_origin, crs), "layer": lname, "name": fname, "properties": props})

    result = {
        "format": loaded["format"], "layers": loaded["layers"], "layers_used": layers_used,
        "srid": primary_crs.get("srid"), "crs": primary_crs.get("crs"),
        "is_geographic": bool(primary_crs.get("is_geographic", True)),
        "is_web_mercator": bool(primary_crs.get("is_web_mercator", False)),
        "unit_scale_m": float(primary_crs.get("unit_scale_m", 1.0)),
        "origin": [round(ref_origin[0], 6), round(ref_origin[1], 6)],
        "buildings": buildings, "roads": roads, "points": points, "holes_count": holes_count,
        "total_features": loaded["total_features"], "returned_features": loaded["returned_features"],
        "offset": loaded["offset"], "truncated": loaded["truncated"], "next_offset": loaded["next_offset"],
        "skipped_by_type": loaded["skipped_by_type"], "wal_mode_detected": loaded.get("wal_mode_detected", False),
    }
    if crs_assumed is not None:
        result["crs_assumed"] = crs_assumed
    if loaded.get("wal_notice"):
        result["wal_notice"] = loaded["wal_notice"]
    return result


def extract_site_geometry(
    path, *, layer=None, height_field=None, default_height_m=12.0,
    road_width_m=6.0, origin=None, max_features=MAX_FEATURES_SITE, offset=0, bbox=None,
):
    """Extract local-metric 3D buildings (with courtyard holes), roads, and points from a GIS file."""
    loaded = load_gis_path(path, layer=layer, max_features=max_features, offset=offset, bbox=bbox)
    return _extract_from_loaded(loaded, height_field=height_field, default_height_m=default_height_m,
                                road_width_m=road_width_m, origin=origin)


def extract_site_geometry_from_bytes(
    data, name, *, layer=None, height_field=None, default_height_m=12.0,
    road_width_m=6.0, origin=None, max_features=MAX_FEATURES_SITE, offset=0, bbox=None, fallback_path=None,
):
    """Extract local-metric 3D buildings, roads, and points from raw GIS bytes."""
    loaded = load_gis_bytes(data, name, layer=layer, max_features=max_features, offset=offset, bbox=bbox, fallback_path=fallback_path)
    return _extract_from_loaded(loaded, height_field=height_field, default_height_m=default_height_m,
                                road_width_m=road_width_m, origin=origin)


def _summarize_loaded(loaded, *, max_features=MAX_FEATURES_INSPECT):
    feats = loaded["features"]
    crs_assumed = _resolve_unknown_crs(feats)
    origin = _choose_origin(feats)
    summarized = []
    for feat in feats[: int(max_features)]:
        geom, crs = feat.get("geometry"), feat.get("crs") or {}
        entry = {
            "layer": feat["layer"], "id": feat["id"],
            "geometry_type": geom.get("type") if isinstance(geom, dict) else None,
            "properties": feat.get("properties") or {},
        }
        if isinstance(geom, dict):
            gb, vcount = _geom_bounds(geom)
            if gb:
                p0, p1 = _project_pt((gb[0], gb[1]), origin, crs), _project_pt((gb[2], gb[3]), origin, crs)
                entry["bounds"] = [round(v, 6) for v in gb]
                entry["local_bounds_m"] = [round(p0[0], 3), round(p0[1], 3), round(p1[0], 3), round(p1[1], 3)]
                entry["size_m"] = [round(abs(p1[0] - p0[0]), 3), round(abs(p1[1] - p0[1]), 3)]
                entry["vertex_count"] = vcount
                entry["coordinates_sample"] = _sample_coords(geom)
        summarized.append(entry)
    summary = {
        "format": loaded["format"], "layer_count": len(loaded["layers"]), "layers": loaded["layers"],
        "local_metric_origin": [round(origin[0], 6), round(origin[1], 6)],
        "total_features": loaded["total_features"], "returned_features": len(summarized),
        "feature_sample_count": len(summarized), "offset": loaded["offset"],
        "truncated": loaded["truncated"], "next_offset": loaded["next_offset"],
        "skipped_by_type": loaded["skipped_by_type"], "wal_mode_detected": loaded.get("wal_mode_detected", False),
        "features": summarized,
    }
    if crs_assumed is not None:
        summary["crs_assumed"] = crs_assumed
    if loaded.get("wal_notice"):
        summary["wal_notice"] = loaded["wal_notice"]
    if loaded.get("pagination_hint"):
        summary["pagination_hint"] = loaded["pagination_hint"]
    return summary


def inspect_gis_path(path, *, layer=None, max_features=MAX_FEATURES_INSPECT, offset=0, bbox=None):
    """Return a structured summary of a GIS file's layers, CRS, bounds, attributes, and sample features."""
    return _summarize_loaded(load_gis_path(path, layer=layer, max_features=max_features, offset=offset, bbox=bbox),
                             max_features=max_features)


def inspect_gis_bytes(data, name, *, layer=None, max_features=MAX_FEATURES_INSPECT, offset=0, bbox=None):
    return _summarize_loaded(load_gis_bytes(data, name, layer=layer, max_features=max_features, offset=offset, bbox=bbox),
                             max_features=max_features)


def extract_reference_text(path, *, max_features=MAX_FEATURES_INSPECT, max_chars=MAX_REFERENCE_CHARS):
    """Format a GIS file into bounded, structurally valid JSON text for angelo_read_reference."""
    return _format_bounded_json(inspect_gis_path(path, max_features=max_features), max_chars=max_chars)


def extract_reference_text_from_bytes(data, name, *, max_features=MAX_FEATURES_INSPECT, max_chars=MAX_REFERENCE_CHARS):
    """Format raw GIS bytes (e.g. from an attached context folder) into bounded, valid JSON text."""
    return _format_bounded_json(inspect_gis_bytes(data, name, max_features=max_features), max_chars=max_chars)


def read_context_folder_gis(workspace, relative, start=0, length=16384):
    """Read and cache a structured GIS summary from a ``context_folder.ReadOnlyFolder``, sliced cleanly at UTF-8 boundaries."""
    return _read_context_folder_gis_impl(
        workspace, relative, start=start, length=length, render_bytes_fn=extract_reference_text_from_bytes,
    )
