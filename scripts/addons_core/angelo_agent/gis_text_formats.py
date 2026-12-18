# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python GeoJSON, KML, and GPX GIS format readers with expat XXE/bomb hardening (split from ``gis_geopackage``)."""

import json
import math
import re
import xml.etree.ElementTree as ET
from xml.parsers import expat

from .gis_crs import (
    GISError,
    MAX_FEATURES_SITE,
    MAX_TOTAL_ATTR_BYTES,
    MAX_XML_DEPTH,
    MAX_XML_ELEMENTS,
    _GEOGRAPHIC_SRIDS,
    _WKB_NAMES,
    _crs_metadata,
    _geom_bounds,
    _geom_in_bbox,
    _json_safe,
    _normalize_bbox,
    _record_skip,
)


def _read_geojson(data, *, layer=None, max_features=MAX_FEATURES_SITE, offset=0, bbox=None):
    bbox = _normalize_bbox(bbox)
    offset = max(0, int(offset or 0))
    max_features = max(1, int(max_features))
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as err:
        raise GISError(f"Malformed GeoJSON: {err}") from err
    if not isinstance(doc, dict):
        raise GISError("GeoJSON root must be a JSON object")

    crs = _crs_metadata(4326, "EPSG", 4326, "WGS 84", "GEOGCS")
    raw_crs = doc.get("crs")
    if isinstance(raw_crs, dict):
        cname = str((raw_crs.get("properties") or {}).get("name") or "")
        m = re.search(r"(\d{4,6})", cname)
        if m:
            code = int(m.group(1))
            crs = _crs_metadata(code, "EPSG", code, cname, "GEOGCS" if code in _GEOGRAPHIC_SRIDS else "PROJCS")

    dtype = doc.get("type")
    if dtype == "FeatureCollection":
        raw_features = doc.get("features") or []
    elif dtype == "Feature":
        raw_features = [doc]
    elif dtype in _WKB_NAMES.values():
        raw_features = [{"type": "Feature", "geometry": doc, "properties": {}}]
    else:
        raise GISError("GeoJSON must be a FeatureCollection, Feature, or Geometry object")

    layer_name = str(doc.get("name") or "geojson")
    if layer is not None and str(layer).strip() and str(layer).strip() != layer_name:
        raise GISError(f"Layer '{layer}' not found in GeoJSON (available: {layer_name})")

    features_out, columns, seen_cols, gtypes = [], [], set(), set()
    bounds, skipped_by_type, attr_budget = None, {}, [0]
    matched_count, has_more = 0, False

    for idx, f in enumerate(raw_features):
        if not isinstance(f, dict):
            _record_skip(skipped_by_type, "Invalid")
            continue
        geom = f.get("geometry") if isinstance(f.get("geometry"), dict) else None
        if geom is None:
            _record_skip(skipped_by_type, "Empty")
            if bbox is not None:
                continue
        else:
            gtype = str(geom.get("type") or "")
            if gtype not in _WKB_NAMES.values():
                _record_skip(skipped_by_type, gtype or "Invalid")
                continue
            if bbox is not None and not _geom_in_bbox(geom, bbox):
                continue
            gtypes.add(gtype)
            gb, _ = _geom_bounds(geom)
            if gb:
                bounds = gb if bounds is None else [
                    min(bounds[0], gb[0]), min(bounds[1], gb[1]), max(bounds[2], gb[2]), max(bounds[3], gb[3])
                ]
        matched_count += 1
        if matched_count <= offset:
            continue
        if len(features_out) >= max_features:
            has_more = True
            continue
        props = f.get("properties") if isinstance(f.get("properties"), dict) else {}
        safe_props = (
            {} if attr_budget[0] >= MAX_TOTAL_ATTR_BYTES
            else {str(k): _json_safe(v, attr_budget) for k, v in props.items() if v is not None}
        )
        for k in safe_props:
            if k not in seen_cols and len(columns) < 64:
                seen_cols.add(k)
                columns.append(k)
        features_out.append({
            "layer": layer_name, "id": f.get("id", idx + 1),
            "geometry": geom, "properties": safe_props, "crs": crs,
        })

    truncated = has_more or (offset + len(features_out) < matched_count)
    return {
        "format": "geojson",
        "layers": [{
            "name": layer_name, "identifier": layer_name, "description": "", "data_type": "features",
            "geometry_column": "geometry", "geometry_type": ", ".join(sorted(gtypes)) or "GEOMETRY",
            "srid": crs["srid"], "crs": crs["crs"], "is_geographic": crs["is_geographic"],
            "is_web_mercator": crs["is_web_mercator"], "unit_scale_m": crs["unit_scale_m"],
            "unit_name": crs["unit_name"], "feature_count": len(raw_features),
            "bounds": bounds, "columns": columns,
        }],
        "features": features_out, "total_features": matched_count, "returned_features": len(features_out),
        "offset": offset, "truncated": truncated,
        "next_offset": (offset + len(features_out)) if truncated else None,
        "skipped_by_type": skipped_by_type, "wal_mode_detected": False,
    }


def _safe_xml_root(data):
    """Reject DOCTYPE/ENTITY declarations (any encoding/offset), deep nesting, and element bombs via expat."""
    parser = expat.ParserCreate()
    state = {"elements": 0, "depth": 0}

    def _forbid(*_args):
        raise GISError("XML DOCTYPE/ENTITY declarations are refused for security")

    def _start(_name, _attrs):
        state["elements"] += 1
        state["depth"] += 1
        if state["elements"] > MAX_XML_ELEMENTS:
            raise GISError(f"XML GIS file exceeds {MAX_XML_ELEMENTS} element safety cap")
        if state["depth"] > MAX_XML_DEPTH:
            raise GISError(f"XML GIS file exceeds {MAX_XML_DEPTH} nesting depth safety cap")

    def _end(_name):
        state["depth"] -= 1

    parser.StartDoctypeDeclHandler = _forbid
    parser.EntityDeclHandler = _forbid
    parser.UnparsedEntityDeclHandler = _forbid
    parser.NotationDeclHandler = _forbid
    parser.ExternalEntityRefHandler = _forbid
    parser.StartElementHandler = _start
    parser.EndElementHandler = _end
    try:
        parser.Parse(data, True)
    except GISError:
        raise
    except expat.ExpatError as err:
        raise GISError(f"Malformed XML GIS file: {err}") from err
    try:
        return ET.fromstring(data)
    except ET.ParseError as err:
        raise GISError(f"Malformed XML GIS file: {err}") from err


def _xml_local(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _parse_kml_coords(text):
    pts = []
    for tok in (text or "").strip().split():
        parts = tok.split(",")
        if len(parts) < 2:
            continue
        try:
            x, y = float(parts[0]), float(parts[1])
            if not (math.isfinite(x) and math.isfinite(y)):
                continue
            if len(parts) >= 3:
                z = float(parts[2])
                pts.append((x, y, z) if math.isfinite(z) else (x, y))
            else:
                pts.append((x, y))
        except ValueError:
            continue
    return pts


def _kml_geom(elem):
    tag = _xml_local(elem.tag)
    if tag == "Point":
        for ch in elem.iter():
            if _xml_local(ch.tag) == "coordinates":
                pts = _parse_kml_coords(ch.text)
                return {"type": "Point", "coordinates": pts[0]} if pts else None
    elif tag == "LineString":
        for ch in elem.iter():
            if _xml_local(ch.tag) == "coordinates":
                pts = _parse_kml_coords(ch.text)
                return {"type": "LineString", "coordinates": pts} if len(pts) >= 2 else None
    elif tag == "Polygon":
        rings = []
        for bound_tag in ("outerBoundaryIs", "innerBoundaryIs"):
            for ch in elem:
                if _xml_local(ch.tag) == bound_tag:
                    for sub in ch.iter():
                        if _xml_local(sub.tag) == "coordinates":
                            pts = _parse_kml_coords(sub.text)
                            if len(pts) >= 3:
                                rings.append(pts)
        return {"type": "Polygon", "coordinates": rings} if rings else None
    elif tag == "MultiGeometry":
        geoms = [g for ch in elem for g in [_kml_geom(ch)] if g is not None]
        return {"type": "GeometryCollection", "geometries": geoms} if geoms else None
    return None


def _read_kml(data, *, layer=None, max_features=MAX_FEATURES_SITE, offset=0, bbox=None):
    bbox = _normalize_bbox(bbox)
    offset = max(0, int(offset or 0))
    max_features = max(1, int(max_features))
    root = _safe_xml_root(data)
    crs = _crs_metadata(4326, "EPSG", 4326, "WGS 84", "GEOGCS")
    all_matched, layers_seen, skipped_by_type, attr_budget = [], {}, {}, [0]

    def _walk(node, folder_name):
        tag = _xml_local(node.tag)
        if tag in ("Folder", "Document"):
            for ch in node:
                if _xml_local(ch.tag) == "name" and (ch.text or "").strip():
                    folder_name = ch.text.strip()[:80]
                    break
            for ch in node:
                _walk(ch, folder_name)
            return
        if tag == "Placemark":
            props, geom = {}, None
            for ch in node:
                ctag = _xml_local(ch.tag)
                if ctag in ("name", "description") and (ch.text or "").strip():
                    props[ctag] = _json_safe(ch.text.strip(), attr_budget)
                elif ctag == "ExtendedData":
                    for sub in ch.iter():
                        stag = _xml_local(sub.tag)
                        if stag == "SimpleData" and sub.attrib.get("name"):
                            props[sub.attrib["name"]] = _json_safe((sub.text or "").strip(), attr_budget)
                        elif stag == "Data" and sub.attrib.get("name"):
                            for val in sub:
                                if _xml_local(val.tag) == "value":
                                    props[sub.attrib["name"]] = _json_safe((val.text or "").strip(), attr_budget)
                elif ctag in ("Point", "LineString", "Polygon", "MultiGeometry"):
                    geom = _kml_geom(ch)
            layers_seen.setdefault(folder_name, []).append((geom, props))
            if layer and folder_name != layer:
                return
            if geom is None:
                _record_skip(skipped_by_type, "Empty")
                if bbox is not None:
                    return
            elif bbox is not None and not _geom_in_bbox(geom, bbox):
                return
            all_matched.append({
                "layer": folder_name, "id": len(all_matched) + 1,
                "geometry": geom, "properties": props, "crs": crs,
            })
            return
        for ch in node:
            _walk(ch, folder_name)

    _walk(root, "kml")
    if layer and layer not in layers_seen:
        avail = ", ".join(sorted(layers_seen)[:12])
        raise GISError(f"Layer '{layer}' not found in KML (available: {avail})")

    features_out = all_matched[offset: offset + max_features]
    truncated = offset + len(features_out) < len(all_matched)
    layers_info = []
    for lname, items in layers_seen.items():
        cols = list(dict.fromkeys(k for _, p in items for k in p))[:64]
        gtypes = sorted({g["type"] for g, _ in items if g and g.get("type")})
        bounds = None
        for g, _ in items:
            gb, _ = _geom_bounds(g)
            if gb:
                bounds = gb if bounds is None else [
                    min(bounds[0], gb[0]), min(bounds[1], gb[1]), max(bounds[2], gb[2]), max(bounds[3], gb[3])
                ]
        layers_info.append({
            "name": lname, "identifier": lname, "description": "", "data_type": "features",
            "geometry_column": "geometry", "geometry_type": ", ".join(gtypes) or "GEOMETRY",
            "srid": 4326, "crs": "EPSG:4326", "is_geographic": True, "is_web_mercator": False,
            "unit_scale_m": 1.0, "unit_name": "degree", "feature_count": len(items),
            "bounds": bounds, "columns": cols,
        })
    return {
        "format": "kml", "layers": layers_info, "features": features_out,
        "total_features": len(all_matched), "returned_features": len(features_out),
        "offset": offset, "truncated": truncated,
        "next_offset": (offset + len(features_out)) if truncated else None,
        "skipped_by_type": skipped_by_type, "wal_mode_detected": False,
    }


def _read_gpx(data, *, layer=None, max_features=MAX_FEATURES_SITE, offset=0, bbox=None):
    bbox = _normalize_bbox(bbox)
    offset = max(0, int(offset or 0))
    max_features = max(1, int(max_features))
    root = _safe_xml_root(data)
    crs = _crs_metadata(4326, "EPSG", 4326, "WGS 84", "GEOGCS")
    all_matched, counts, attr_budget = [], {"waypoints": 0, "routes": 0, "tracks": 0}, [0]

    def _pt(el):
        try:
            lat, lon = float(el.attrib["lat"]), float(el.attrib["lon"])
        except (KeyError, ValueError):
            return None
        if not (math.isfinite(lat) and math.isfinite(lon)):
            return None
        for ch in el:
            if _xml_local(ch.tag) == "ele" and ch.text:
                try:
                    z = float(ch.text)
                    if math.isfinite(z):
                        return (lon, lat, z)
                except ValueError:
                    pass
        return (lon, lat)

    for el in root:
        tag = _xml_local(el.tag)
        if tag == "wpt":
            pt = _pt(el)
            if pt:
                counts["waypoints"] += 1
                if layer in (None, "waypoints"):
                    geom = {"type": "Point", "coordinates": pt}
                    if bbox is None or _geom_in_bbox(geom, bbox):
                        props = {_xml_local(c.tag): _json_safe((c.text or "").strip(), attr_budget)
                                 for c in el if _xml_local(c.tag) in ("name", "desc", "type") and (c.text or "").strip()}
                        all_matched.append({"layer": "waypoints", "id": counts["waypoints"],
                                            "geometry": geom, "properties": props, "crs": crs})
        elif tag == "rte":
            pts = [p for c in el if _xml_local(c.tag) == "rtept" for p in [_pt(c)] if p]
            if len(pts) >= 2:
                counts["routes"] += 1
                if layer in (None, "routes"):
                    geom = {"type": "LineString", "coordinates": pts}
                    if bbox is None or _geom_in_bbox(geom, bbox):
                        props = {_xml_local(c.tag): _json_safe((c.text or "").strip(), attr_budget)
                                 for c in el if _xml_local(c.tag) in ("name", "desc") and (c.text or "").strip()}
                        all_matched.append({"layer": "routes", "id": counts["routes"],
                                            "geometry": geom, "properties": props, "crs": crs})
        elif tag == "trk":
            props = {_xml_local(c.tag): _json_safe((c.text or "").strip(), attr_budget)
                     for c in el if _xml_local(c.tag) in ("name", "desc") and (c.text or "").strip()}
            for seg in el:
                if _xml_local(seg.tag) == "trkseg":
                    pts = [p for c in seg if _xml_local(c.tag) == "trkpt" for p in [_pt(c)] if p]
                    if len(pts) >= 2:
                        counts["tracks"] += 1
                        if layer in (None, "tracks"):
                            geom = {"type": "LineString", "coordinates": pts}
                            if bbox is None or _geom_in_bbox(geom, bbox):
                                all_matched.append({"layer": "tracks", "id": counts["tracks"],
                                                    "geometry": geom, "properties": props, "crs": crs})

    if layer and layer not in ("waypoints", "routes", "tracks"):
        raise GISError(f"Layer '{layer}' not found in GPX (available: waypoints, routes, tracks)")

    features_out = all_matched[offset: offset + max_features]
    truncated = offset + len(features_out) < len(all_matched)
    layers_info = [
        {"name": k, "identifier": k, "description": "", "data_type": "features", "geometry_column": "geometry",
         "geometry_type": "Point" if k == "waypoints" else "LineString", "srid": 4326, "crs": "EPSG:4326",
         "is_geographic": True, "is_web_mercator": False, "unit_scale_m": 1.0, "unit_name": "degree",
         "feature_count": v, "bounds": None, "columns": ["name", "desc"]}
        for k, v in counts.items() if v > 0
    ]
    return {
        "format": "gpx", "layers": layers_info, "features": features_out,
        "total_features": len(all_matched), "returned_features": len(features_out),
        "offset": offset, "truncated": truncated,
        "next_offset": (offset + len(features_out)) if truncated else None,
        "skipped_by_type": {}, "wal_mode_detected": False,
    }
