# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python GIS constants, symlink-free file reader, WKT1/WKT2 CRS parser, and bbox helpers (NO_NUMPY_OK)."""

import errno
import hashlib
import json
import math
import os
import stat
import sys
from pathlib import Path

GIS_SUFFIXES = frozenset({".gpkg", ".geojson", ".kml", ".gpx"})
GIS_TEXT_SUFFIXES = frozenset({".geojson", ".kml", ".gpx"})
MAX_GPKG_BYTES = 100 * 1024 * 1024
MAX_TEXT_GIS_BYTES = 25 * 1024 * 1024
MAX_REFERENCE_CHARS = 900_000
MAX_LAYERS = 64
MAX_FEATURES_INSPECT = 250
MAX_FEATURES_SITE = 16384
MAX_VERTICES_PER_GEOM = 32768
MAX_TOTAL_VERTICES = 500_000
MAX_TOTAL_ATTR_BYTES = 16 * 1024 * 1024
MAX_WKB_DEPTH = 8
MAX_XML_ELEMENTS = 200_000
MAX_XML_DEPTH = 64
SQLITE_MAGIC = b"SQLite format 3\x00"
SQLITE_STEP_LIMIT = 5_000_000
SQLITE_DEADLINE_S = 5.0

_GEOGRAPHIC_SRIDS = frozenset({4326, 4269, 4258, 4322, 4167, 4283, 4612, 4674, 4979, 84})
_WEB_MERCATOR_SRIDS = frozenset({3857, 900913, 3785})
_ANGULAR_UNIT_TOKENS = ("degree", "deg", "radian", "rad", "grad", "gon", "arc-second", "arc-minute", "sexagesimal")
_HEIGHT_FIELDS = ("height", "building:height", "h", "height_m", "elev_height", "z_height", "roof_height")
_LEVEL_FIELDS = ("building:levels", "levels", "floors", "num_floors", "storeys", "stories")
_WIDTH_FIELDS = ("width", "width_m", "road_width", "lanes")
_NAME_FIELDS = ("name", "title", "label", "id", "fid", "osm_id")
_WKB_NAMES = {
    1: "Point", 2: "LineString", 3: "Polygon",
    4: "MultiPoint", 5: "MultiLineString", 6: "MultiPolygon", 7: "GeometryCollection",
}
_WKB_UNSUPPORTED_NAMES = {
    8: "CircularString", 9: "CompoundCurve", 10: "CurvePolygon",
    11: "MultiCurve", 12: "MultiSurface", 13: "Curve", 14: "Surface",
    15: "PolyhedralSurface", 16: "TIN", 17: "Triangle",
}
_GPB_ENVELOPE_BYTES = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}
_OS_SYMLINK_ROOTS = frozenset({"/var", "/tmp", "/etc"}) if sys.platform == "darwin" else frozenset()


class GISError(ValueError):
    """Raised when a GIS file is invalid, unsupported, or violates safety caps."""


class UnsupportedGeometryError(GISError):
    """Raised when a WKB geometry uses an ISO curved/surface type not supported for polygon massing."""

    def __init__(self, geom_type_name):
        super().__init__(f"Unsupported WKB geometry type: {geom_type_name}")
        self.geom_type_name = str(geom_type_name)


def is_gis_path(path):
    return Path(str(path)).suffix.lower() in GIS_SUFFIXES


def _is_geojson_bytes(data):
    if not data:
        return False
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError):
        return False
    return isinstance(doc, dict) and doc.get("type") in (
        "FeatureCollection", "Feature", *_WKB_NAMES.values(),
    )


def _detect_format(path_or_name, data=None):
    suffix = Path(str(path_or_name or "")).suffix.lower()
    if suffix == ".gpkg":
        return "geopackage"
    if suffix == ".geojson":
        return "geojson"
    if suffix == ".kml":
        return "kml"
    if suffix == ".gpx":
        return "gpx"
    if suffix == ".json":
        if data is None or _is_geojson_bytes(data):
            return "geojson"
        raise GISError("JSON file is not a valid GeoJSON object (expected FeatureCollection, Feature, or Geometry)")
    if data and data.startswith(SQLITE_MAGIC):
        return "geopackage"
    raise GISError(f"Unsupported GIS format: {suffix or 'unknown'} (expected .gpkg, .geojson, .kml, or .gpx)")


def _reject_symlinks(fp):
    """Reject symlinks/junctions on the target and user-controlled parent directories."""
    if fp.is_symlink() or getattr(fp, "is_junction", lambda: False)():
        raise GISError("GIS path must be a regular file, not a symlink")
    cur = fp.parent
    checked = 0
    while cur != cur.parent and checked < 64:
        checked += 1
        if str(cur) not in _OS_SYMLINK_ROOTS:
            if cur.is_symlink() or getattr(cur, "is_junction", lambda: False)():
                raise GISError("GIS path cannot traverse a symlink or junction directory")
        cur = cur.parent


def _read_bounded_file(path, fmt):
    fp = Path(path)
    _reject_symlinks(fp)
    limit = MAX_GPKG_BYTES if fmt == "geopackage" else MAX_TEXT_GIS_BYTES
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(fp), flags)
    except OSError as err:
        if err.errno in (errno.ELOOP, errno.EMLINK):
            raise GISError("GIS path must be a regular file, not a symlink") from err
        if err.errno == errno.ENOENT:
            raise GISError(f"GIS file not found: {fp.name}") from err
        raise GISError(f"Unable to open GIS file {fp.name}: {err.strerror or err}") from err
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise GISError(f"GIS path must be a regular file: {fp.name}")
        if st.st_size <= 0:
            raise GISError(f"GIS file is empty: {fp.name}")
        if st.st_size > limit:
            raise GISError(f"GIS file exceeds {limit // (1024 * 1024)} MB safety cap: {fp.name}")
        chunks, total = [], 0
        with os.fdopen(fd, "rb", closefd=False) as fh:
            while True:
                buf = fh.read(min(1024 * 1024, limit + 1 - total))
                if not buf:
                    break
                total += len(buf)
                if total > limit:
                    raise GISError(f"GIS file exceeds {limit // (1024 * 1024)} MB safety cap: {fp.name}")
                chunks.append(buf)
        data = b"".join(chunks)
    finally:
        os.close(fd)
    if not data:
        raise GISError(f"GIS file is empty: {fp.name}")
    if Path(str(path)).suffix.lower() == ".json" and not _is_geojson_bytes(data):
        raise GISError("JSON file is not a valid GeoJSON object (expected FeatureCollection, Feature, or Geometry)")
    return data


def read_gis_file_verified(path):
    """Read a GIS file safely (O_NOFOLLOW + bounded) and return ``(bytes, sha256_hex, format)``."""
    fmt = _detect_format(path)
    data = _read_bounded_file(path, fmt)
    return data, hashlib.sha256(data).hexdigest(), fmt


def _wkt_parse_node(text, pos):
    """Parse one WKT node ``KEYWORD[arg1, arg2, ...]`` starting at ``pos`` -> ``(node, next_pos)``."""
    n = len(text)
    while pos < n and text[pos] in " \t\r\n,":
        pos += 1
    if pos >= n:
        return None, pos
    if text[pos] == '"':
        pos += 1
        chars = []
        while pos < n:
            ch = text[pos]
            if ch == '"':
                if pos + 1 < n and text[pos + 1] == '"':
                    chars.append('"')
                    pos += 2
                    continue
                pos += 1
                break
            chars.append(ch)
            pos += 1
        return ("STR", "".join(chars)), pos
    start = pos
    while pos < n and text[pos] not in "[],\" \t\r\n":
        pos += 1
    token = text[start:pos]
    while pos < n and text[pos] in " \t\r\n":
        pos += 1
    if pos < n and text[pos] == "[":
        pos += 1
        children = []
        while pos < n:
            while pos < n and text[pos] in " \t\r\n,":
                pos += 1
            if pos >= n or text[pos] == "]":
                pos += 1
                break
            child, pos = _wkt_parse_node(text, pos)
            if child is not None:
                children.append(child)
        return ("NODE", token.upper(), children), pos
    return ("ATOM", token), pos


def _wkt_unit_from_node(node):
    """Extract ``(scale_m, unit_name)`` from a WKT1 ``UNIT`` or WKT2 ``LENGTHUNIT`` node, rejecting angular units."""
    if not node or node[0] != "NODE" or node[1] not in ("UNIT", "LENGTHUNIT"):
        return None
    children = node[2]
    if len(children) < 2:
        return None
    uname = children[0][1] if children[0][0] in ("STR", "ATOM") else ""
    if any(tok in uname.lower() for tok in _ANGULAR_UNIT_TOKENS):
        return None
    raw_val = children[1][1] if children[1][0] in ("ATOM", "STR") else ""
    try:
        val = float(raw_val)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(val) and 0.0001 <= val <= 10000.0):
        return None
    return val, uname


def _extract_proj_linear_unit(wkt):
    """Extract top-level linear unit from WKT1 PROJCS or WKT2 PROJCRS, never from nested GEOGCS/BASEGEOGCRS."""
    if not wkt or len(wkt) > 32768:
        return None
    root, _ = _wkt_parse_node(wkt, 0)
    if not root or root[0] != "NODE":
        return None

    def _from_proj(node):
        for child in node[2]:
            if child[0] == "NODE" and child[1] in ("LENGTHUNIT", "UNIT"):
                found = _wkt_unit_from_node(child)
                if found is not None:
                    return found
        for child in node[2]:
            if child[0] == "NODE" and child[1] in ("CS", "AXIS"):
                found = _from_proj(child)
                if found is not None:
                    return found
        return None

    kw = root[1]
    if kw in ("PROJCS", "PROJCRS", "PROJECTEDCRS"):
        return _from_proj(root)
    if kw in ("COMPD_CS", "COMPOUNDCRS"):
        for child in root[2]:
            if child[0] == "NODE" and child[1] in ("PROJCS", "PROJCRS", "PROJECTEDCRS"):
                found = _from_proj(child)
                if found is not None:
                    return found
    return None


def _crs_metadata(srid, org, org_id, srs_name, definition):
    eff_srid = int(org_id) if org_id is not None else (int(srid) if srid is not None else None)
    org_text = str(org or "").upper()
    wkt = str(definition or "")
    wkt_upper = wkt.upper()
    name = str(srs_name or "")
    crs_label = f"{org_text}:{eff_srid}" if org_text and eff_srid is not None else (name or f"SRID:{eff_srid or 0}")
    is_geo = is_web_mercator = crs_unknown = False
    unit_scale, unit_name = 1.0, "metre"

    if (eff_srid in _WEB_MERCATOR_SRIDS or "PSEUDO-MERCATOR" in wkt_upper or "WEB MERCATOR" in wkt_upper
            or "WEB MERCATOR" in name.upper() or "PSEUDO-MERCATOR" in name.upper()):
        is_web_mercator, unit_name = True, "metre (Web Mercator)"
    elif "PROJCS" in wkt_upper or "PROJCRS" in wkt_upper or "PROJECTEDCRS" in wkt_upper:
        parsed = _extract_proj_linear_unit(wkt)
        if parsed is not None:
            unit_scale, unit_name = parsed
    elif "GEOGCS" in wkt_upper or "GEOGCRS" in wkt_upper or "GEOGRAPHICCRS" in wkt_upper:
        is_geo, unit_name = True, "degree"
    elif eff_srid in _GEOGRAPHIC_SRIDS or "WGS 84" in name.upper() or "CRS84" in name.upper():
        is_geo, unit_name = True, "degree"
    elif eff_srid is None or eff_srid <= 0:
        is_geo, crs_unknown, unit_name = True, True, "unknown"
    return {
        "srid": eff_srid, "crs": crs_label, "srs_name": name, "is_geographic": is_geo,
        "is_web_mercator": is_web_mercator, "crs_unknown": crs_unknown,
        "unit_scale_m": unit_scale, "unit_name": unit_name,
    }


def _crs_key(crs):
    if not isinstance(crs, dict) or crs.get("crs_unknown"):
        return None
    return (
        crs.get("srid"), bool(crs.get("is_geographic", True)),
        bool(crs.get("is_web_mercator", False)), round(float(crs.get("unit_scale_m", 1.0)), 6),
    )


def _json_safe(val, attr_budget=None):
    if val is None or isinstance(val, (bool, int)):
        return val
    if isinstance(val, float):
        return val if math.isfinite(val) else None
    if isinstance(val, (bytes, bytearray, memoryview)):
        return f"<binary:{len(val)}B>"
    text = str(val)
    if len(text) > 240:
        text = text[:240]
    if attr_budget is not None:
        attr_budget[0] += len(text)
    return text


def _iter_coords(geom):
    if not isinstance(geom, dict):
        return
    gtype, coords = geom.get("type"), geom.get("coordinates")
    if gtype == "Point" and isinstance(coords, (list, tuple)) and len(coords) >= 2:
        yield coords
    elif gtype in ("LineString", "MultiPoint") and isinstance(coords, (list, tuple)):
        for c in coords:
            if isinstance(c, (list, tuple)) and len(c) >= 2:
                yield c
    elif gtype in ("Polygon", "MultiLineString") and isinstance(coords, (list, tuple)):
        for seq in coords:
            if isinstance(seq, (list, tuple)):
                for c in seq:
                    if isinstance(c, (list, tuple)) and len(c) >= 2:
                        yield c
    elif gtype == "MultiPolygon" and isinstance(coords, (list, tuple)):
        for poly in coords:
            if isinstance(poly, (list, tuple)):
                for ring in poly:
                    if isinstance(ring, (list, tuple)):
                        for c in ring:
                            if isinstance(c, (list, tuple)) and len(c) >= 2:
                                yield c
    elif gtype == "GeometryCollection":
        for sub in geom.get("geometries") or ():
            yield from _iter_coords(sub)


def _geom_bounds(geom):
    minx = miny = float("inf")
    maxx = maxy = float("-inf")
    count = 0
    for c in _iter_coords(geom):
        try:
            x, y = float(c[0]), float(c[1])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        count += 1
        minx, maxx = min(minx, x), max(maxx, x)
        miny, maxy = min(miny, y), max(maxy, y)
    return ([minx, miny, maxx, maxy], count) if count else (None, 0)


def _normalize_bbox(bbox):
    if bbox is None:
        return None
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        raise GISError("bbox must be [min_x, min_y, max_x, max_y]")
    vals = [float(v) for v in bbox]
    if not all(math.isfinite(v) for v in vals):
        raise GISError("bbox coordinates must be finite numbers")
    return (min(vals[0], vals[2]), min(vals[1], vals[3]), max(vals[0], vals[2]), max(vals[1], vals[3]))


def _boxes_intersect(box_a, box_b):
    return not (box_a[2] < box_b[0] or box_a[0] > box_b[2] or box_a[3] < box_b[1] or box_a[1] > box_b[3])


def _geom_in_bbox(geom, bbox, *, pre_env=None):
    if bbox is None:
        return True
    if pre_env is not None and not _boxes_intersect(pre_env, bbox):
        return False
    gb, _ = _geom_bounds(geom)
    return gb is not None and _boxes_intersect(gb, bbox)


def _sample_coords(geom, max_pts=24):
    pts = []
    for c in _iter_coords(geom):
        try:
            x, y = float(c[0]), float(c[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(x) and math.isfinite(y):
            pts.append([round(x, 6), round(y, 6)])
    if len(pts) <= max_pts:
        return pts
    step = max(1, len(pts) // max_pts)
    sampled = pts[::step][: max_pts - 1]
    if sampled[-1] != pts[-1]:
        sampled.append(pts[-1])
    return sampled


def _record_skip(skipped_by_type, reason):
    skipped_by_type[reason] = skipped_by_type.get(reason, 0) + 1


def _allocate_layer_budgets(layer_counts, max_features):
    """Distribute ``max_features`` fairly across multiple layers so Layer 1 never starves Layers 2+."""
    n = len(layer_counts)
    if n == 0 or max_features <= 0:
        return [0] * n
    alloc, rem_budget, active = [0] * n, int(max_features), list(range(n))
    while active and rem_budget > 0:
        share, next_active = max(1, rem_budget // len(active)), []
        for idx in active:
            if rem_budget <= 0:
                break
            give = min(max(0, layer_counts[idx] - alloc[idx]), share, rem_budget)
            alloc[idx] += give
            rem_budget -= give
            if alloc[idx] < layer_counts[idx]:
                next_active.append(idx)
        active = next_active
    return alloc
