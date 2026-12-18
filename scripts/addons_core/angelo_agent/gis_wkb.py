# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python OGC GeoPackage Binary (GPB) & ISO/EWKB geometry parser (split from ``gis_geopackage``)."""

import math
import struct

from .gis_crs import (
    GISError,
    MAX_TOTAL_VERTICES,
    MAX_VERTICES_PER_GEOM,
    MAX_WKB_DEPTH,
    UnsupportedGeometryError,
    _GPB_ENVELOPE_BYTES,
    _WKB_NAMES,
    _WKB_UNSUPPORTED_NAMES,
)


def _parse_wkb_geom(buf, offset, depth=0, budget=None, total_budget=None):
    """Parse ISO/OGC/EWKB geometry starting at ``offset`` -> ``(geom_dict, next_offset, ewkb_srid)``."""
    if depth > MAX_WKB_DEPTH:
        raise GISError("WKB geometry nesting exceeds safety depth")
    if budget is None:
        budget = [0]
    if offset + 5 > len(buf):
        raise GISError("Truncated WKB geometry header")
    byte_order = buf[offset]
    if byte_order == 1:
        endian = "<"
    elif byte_order == 0:
        endian = ">"
    else:
        raise GISError(f"Invalid WKB byte order: {byte_order}")
    raw_type = struct.unpack_from(endian + "I", buf, offset + 1)[0]
    offset += 5

    has_z = bool(raw_type & 0x80000000)
    has_m = bool(raw_type & 0x40000000)
    has_srid = bool(raw_type & 0x20000000)
    base_raw = raw_type & 0x0FFFFFFF
    if base_raw >= 3000:
        has_z, has_m, geom_code = True, True, base_raw - 3000
    elif base_raw >= 2000:
        has_m, geom_code = True, base_raw - 2000
    elif base_raw >= 1000:
        has_z, geom_code = True, base_raw - 1000
    else:
        geom_code = base_raw
    ewkb_srid = None
    if has_srid:
        if offset + 4 > len(buf):
            raise GISError("Truncated EWKB SRID")
        ewkb_srid = struct.unpack_from(endian + "I", buf, offset)[0]
        offset += 4

    dims = 2 + (1 if has_z else 0) + (1 if has_m else 0)
    coord_bytes = dims * 8
    coord_fmt = endian + ("d" * dims)

    def _read_point(pos):
        if pos + coord_bytes > len(buf):
            raise GISError("Truncated WKB point")
        budget[0] += 1
        if budget[0] > MAX_VERTICES_PER_GEOM:
            raise GISError("Geometry vertex count exceeds safety cap")
        if total_budget is not None:
            total_budget[0] += 1
            if total_budget[0] > MAX_TOTAL_VERTICES:
                raise GISError("Cumulative GIS vertex count exceeds safety cap")
        vals = struct.unpack_from(coord_fmt, buf, pos)
        if not (math.isfinite(vals[0]) and math.isfinite(vals[1])):
            return None, pos + coord_bytes
        pt = (vals[0], vals[1], vals[2]) if has_z and math.isfinite(vals[2]) else (vals[0], vals[1])
        return pt, pos + coord_bytes

    def _read_ring(pos):
        if pos + 4 > len(buf):
            raise GISError("Truncated WKB coordinate sequence")
        count = struct.unpack_from(endian + "I", buf, pos)[0]
        pos += 4
        if count > MAX_VERTICES_PER_GEOM or pos + count * coord_bytes > len(buf):
            raise GISError("WKB coordinate sequence exceeds bounds")
        pts = []
        for _ in range(count):
            pt, pos = _read_point(pos)
            if pt is not None:
                pts.append(pt)
        return pts, pos

    gtype = _WKB_NAMES.get(geom_code)
    if gtype is None:
        unsupported = _WKB_UNSUPPORTED_NAMES.get(geom_code, f"WKBType_{geom_code}")
        raise UnsupportedGeometryError(unsupported)
    if gtype == "Point":
        pt, offset = _read_point(offset)
        return ({"type": "Point", "coordinates": pt} if pt is not None else None), offset, ewkb_srid
    if gtype == "LineString":
        pts, offset = _read_ring(offset)
        return {"type": "LineString", "coordinates": pts}, offset, ewkb_srid
    if gtype == "Polygon":
        if offset + 4 > len(buf):
            raise GISError("Truncated WKB polygon")
        nrings = struct.unpack_from(endian + "I", buf, offset)[0]
        offset += 4
        if nrings > 4096:
            raise GISError("WKB polygon ring count exceeds safety cap")
        rings = []
        for _ in range(nrings):
            ring, offset = _read_ring(offset)
            if ring:
                rings.append(ring)
        return {"type": "Polygon", "coordinates": rings}, offset, ewkb_srid
    if gtype in ("MultiPoint", "MultiLineString", "MultiPolygon", "GeometryCollection"):
        if offset + 4 > len(buf):
            raise GISError(f"Truncated WKB {gtype}")
        nsub = struct.unpack_from(endian + "I", buf, offset)[0]
        offset += 4
        if nsub > 4096:
            raise GISError(f"WKB {gtype} part count exceeds safety cap")
        parts = []
        for _ in range(nsub):
            part, offset, sub_srid = _parse_wkb_geom(buf, offset, depth + 1, budget, total_budget)
            if ewkb_srid is None and sub_srid is not None:
                ewkb_srid = sub_srid
            if part is not None:
                parts.append(part)
        if gtype == "GeometryCollection":
            return {"type": "GeometryCollection", "geometries": parts}, offset, ewkb_srid
        return {"type": gtype, "coordinates": [p["coordinates"] for p in parts if "coordinates" in p]}, offset, ewkb_srid
    return None, offset, ewkb_srid


def parse_gpkg_geometry_with_srid(blob, *, total_budget=None):
    """Parse GPB/WKB blob -> ``(geom_dict_or_None, srid_or_None, gpb_envelope_or_None)``."""
    if not blob:
        return None, None, None
    if isinstance(blob, memoryview):
        blob = blob.tobytes()
    if not isinstance(blob, (bytes, bytearray)) or len(blob) < 5:
        return None, None, None
    if blob[:2] == b"GP":
        if len(blob) < 8:
            return None, None, None
        flags = blob[3]
        gpb_endian = "<" if (flags & 0x01) else ">"
        gpb_srid = struct.unpack_from(gpb_endian + "i", blob, 4)[0]
        env_code = (flags >> 1) & 0x07
        empty = bool((flags >> 4) & 0x01)
        if empty or env_code not in _GPB_ENVELOPE_BYTES:
            return None, (gpb_srid if gpb_srid > 0 else None), None
        env_bytes = _GPB_ENVELOPE_BYTES[env_code]
        env = None
        if env_bytes >= 32 and 8 + 32 <= len(blob):
            minx, maxx, miny, maxy = struct.unpack_from(gpb_endian + "4d", blob, 8)
            if all(math.isfinite(v) for v in (minx, maxx, miny, maxy)):
                env = (minx, miny, maxx, maxy)
        wkb_offset = 8 + env_bytes
        if wkb_offset >= len(blob):
            return None, (gpb_srid if gpb_srid > 0 else None), env
        geom, _, ewkb_srid = _parse_wkb_geom(blob, wkb_offset, total_budget=total_budget)
        eff_srid = gpb_srid if gpb_srid > 0 else ewkb_srid
        return geom, eff_srid, env
    if blob[0] in (0, 1):
        geom, _, ewkb_srid = _parse_wkb_geom(blob, 0, total_budget=total_budget)
        return geom, ewkb_srid, None
    return None, None, None


def parse_gpkg_geometry(blob):
    """Parse an OGC GeoPackage Binary (GPB) blob (or raw WKB fallback) into a GeoJSON-like geometry dict."""
    geom, _, _ = parse_gpkg_geometry_with_srid(blob)
    return geom
