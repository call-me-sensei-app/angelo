# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema, pre-validation, symmetry & stats for ``mesh_from_data`` (NO_NUMPY_OK)."""

from collections import OrderedDict
import hashlib
import json
import math
import re

from .action_schema_types import (
    ALIAS,
    ANGLES,
    MAX_EDGES,
    MAX_FACES,
    MAX_VERTICES,
    NULLABLE_POINTER,
    SCALE,
    array,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
    vector,
)

MAX_INLINE_VERTS = 50_000
MAX_INLINE_FACES = 100_000
MAX_INLINE_EDGES = 100_000
MAX_COORD = 100_000.0
_AXES = ("X", "Y", "Z")
_AXIS_IDX = {"X": 0, "Y": 1, "Z": 2}
_UV_MODES = ("NONE", "BOX", "SMART")
_SHADE_MODES = ("FLAT", "SMOOTH", "AUTO_SMOOTH")
_NON_IDENT_RE = re.compile(r"[^A-Za-z0-9_]+")
_HEX_RE = re.compile(r"^#([0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})$")

_FLAT_VERTS = array(number(-MAX_COORD, MAX_COORD), 3, MAX_INLINE_VERTS * 3)
_NESTED_VERTS = array(vector(limit=MAX_COORD), 1, MAX_INLINE_VERTS)
_FLAT_EDGES = array(integer(0, MAX_INLINE_VERTS - 1), 2, MAX_INLINE_EDGES * 2)
_NESTED_EDGES = array(array(integer(0, MAX_INLINE_VERTS - 1), 2, 2), 0, MAX_INLINE_EDGES)
_RADIAL_SCHEMA = obj({"count": integer(2, 64), "axis": enum(_AXES, "Z")}, ["count"])

MESH_FROM_DATA_SCHEMA = obj({
    "name": text(default="Angelo Mesh"),
    "alias": ALIAS,
    "unit_scale": number(1e-6, 10000.0, 1.0),
    "verts": {"oneOf": [_FLAT_VERTS, _NESTED_VERTS]},
    "faces": nullable(array(array(integer(0, MAX_INLINE_VERTS - 1), 3, 64), 0, MAX_INLINE_FACES)),
    "faces_quads": nullable(array(integer(0, MAX_INLINE_VERTS - 1), 0, MAX_INLINE_FACES * 4)),
    "faces_tris": nullable(array(integer(0, MAX_INLINE_VERTS - 1), 0, MAX_INLINE_FACES * 3)),
    "edges": nullable({"oneOf": [_FLAT_EDGES, _NESTED_EDGES]}),
    "mirror": array(enum(_AXES), 0, 3, []),
    "radial": nullable(_RADIAL_SCHEMA),
    "quantize": nullable(number(1e-7, 100.0)),
    "merge_distance": number(0.0, 10.0, 0.0),
    "uv": enum(_UV_MODES, "NONE"),
    "shade": enum(_SHADE_MODES, "AUTO_SMOOTH"),
    "smooth_angle_deg": number(0.0, 180.0, 35.0),
    "material": nullable(text()),
    "base_color": nullable(array(number(0.0, 1.0), 4, 4)),
    "collection": nullable(text()),
    "parent": NULLABLE_POINTER,
    "location": vector([0, 0, 0]),
    "rotation": ANGLES,
    "rotation_deg": nullable(vector(limit=3600.0)),
    "scale": SCALE,
}, ["verts"])

MESH_FROM_DATA_SCHEMAS = {"mesh_from_data": MESH_FROM_DATA_SCHEMA}
MESH_FROM_DATA_SCENE_KINDS = frozenset()
MESH_FROM_DATA_CREATE_KINDS = frozenset({"mesh_from_data"})
MESH_FROM_DATA_MUTATIONS = {"mesh_from_data": ["object", "mesh"]}
MESH_FROM_DATA_CREATES = {"mesh_from_data": ["object", "mesh"]}
MESH_FROM_DATA_GEOMETRY_KEEPS = frozenset({"mesh_from_data"})
MESH_FROM_DATA_NOTES = {
    "mesh_from_data": (
        "mesh_from_data: builds a mesh directly from inline flat/nested verts and faces/faces_quads/faces_tris/edges "
        "with unit_scale, mirror winding flip, radial arrays, quantization, merge_distance weld, UV, shade, and inline material/parent/collection."
    ),
}


def derive_alias(name):
    """Derive a valid ``^[A-Za-z][A-Za-z0-9_]{0,31}$`` alias stem from an object name."""
    cleaned = _NON_IDENT_RE.sub("_", str(name or "").strip()).strip("_").lower()
    if not cleaned:
        return "mesh_obj"
    return (("m_" + cleaned) if not cleaned[0].isalpha() else cleaned)[:32]


def parse_material_spec(material, base_color=None):
    """Parse inline material name / hex color / RGBA tuple into ``(mat_name, rgba_or_None)``."""
    rgba, mat_name = None, None
    for src in (base_color, material):
        if isinstance(src, (list, tuple)) and len(src) in (3, 4):
            vals = [float(c) for c in src] + ([1.0] if len(src) == 3 else [])
            rgba = tuple(max(0.0, min(1.0, v)) for v in vals)
    if isinstance(material, str) and material.strip():
        s = material.strip()
        m = _HEX_RE.match(s)
        if m:
            hx = m.group(1)
            rgba = (
                int(hx[0:2], 16) / 255.0, int(hx[2:4], 16) / 255.0,
                int(hx[4:6], 16) / 255.0, int(hx[6:8], 16) / 255.0 if len(hx) == 8 else 1.0,
            )
            mat_name = f"Mat_{hx.upper()}"
        else:
            mat_name = s
    return mat_name, rgba


def _parse_verts(raw_verts, unit_scale, quantize):
    if not isinstance(raw_verts, list) or not raw_verts:
        raise ValueError("mesh_from_data verts must be a non-empty flat or nested list")
    if isinstance(raw_verts[0], (list, tuple)):
        if len(raw_verts) > MAX_INLINE_VERTS:
            raise ValueError(f"mesh_from_data exceeds {MAX_INLINE_VERTS} inline vertices ({len(raw_verts)} given)")
        pts = []
        for idx, pt in enumerate(raw_verts):
            if not isinstance(pt, (list, tuple)) or len(pt) != 3:
                raise ValueError(f"mesh_from_data verts[{idx}] must be a 3-element [x, y, z] list")
            pts.append((float(pt[0]), float(pt[1]), float(pt[2])))
    else:
        if len(raw_verts) % 3 != 0:
            raise ValueError(f"mesh_from_data flat verts length must be a multiple of 3 ({len(raw_verts)} given)")
        if len(raw_verts) // 3 > MAX_INLINE_VERTS:
            raise ValueError(f"mesh_from_data exceeds {MAX_INLINE_VERTS} inline vertices")
        pts = [(float(raw_verts[i]), float(raw_verts[i + 1]), float(raw_verts[i + 2])) for i in range(0, len(raw_verts), 3)]

    out, q = [], float(quantize) if quantize is not None else 0.0
    for idx, (x, y, z) in enumerate(pts):
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            raise ValueError(f"mesh_from_data verts[{idx}] contains non-finite coordinates")
        sx, sy, sz = x * unit_scale, y * unit_scale, z * unit_scale
        if q > 0.0:
            sx, sy, sz = round(sx / q) * q, round(sy / q) * q, round(sz / q) * q
        if max(abs(sx), abs(sy), abs(sz)) > MAX_COORD:
            raise ValueError(f"mesh_from_data verts[{idx}] exceeds coordinate bound {MAX_COORD}")
        out.append((sx, sy, sz))
    return out


def _check_idx(idx, n_verts, label):
    if isinstance(idx, bool) or not isinstance(idx, int) or idx < 0 or idx >= n_verts:
        raise ValueError(f"mesh_from_data {label} index {idx!r} out of range [0, {n_verts - 1}]")
    return idx


def _parse_faces(params, n_verts):
    faces = []
    if params.get("faces") is not None:
        for fi, face in enumerate(params["faces"]):
            if not isinstance(face, (list, tuple)) or len(face) < 3:
                raise ValueError(f"mesh_from_data faces[{fi}] must have at least 3 vertices")
            tup = tuple(_check_idx(i, n_verts, f"faces[{fi}]") for i in face)
            if len(set(tup)) < 3:
                raise ValueError(f"mesh_from_data faces[{fi}] is degenerate (<3 unique vertices)")
            faces.append(tup)
    for key, stride in (("faces_quads", 4), ("faces_tris", 3)):
        raw = params.get(key)
        if raw is None:
            continue
        if len(raw) % stride != 0:
            raise ValueError(f"mesh_from_data {key} length must be a multiple of {stride} ({len(raw)} given)")
        for i in range(0, len(raw), stride):
            tup = tuple(_check_idx(raw[i + k], n_verts, f"{key}[{i // stride}]") for k in range(stride))
            if len(set(tup)) < 3:
                raise ValueError(f"mesh_from_data {key}[{i // stride}] is degenerate (<3 unique vertices)")
            faces.append(tup)
    return faces


def _parse_edges(raw_edges, n_verts):
    if not raw_edges:
        return []
    pairs = raw_edges if isinstance(raw_edges[0], (list, tuple)) else None
    if pairs is None:
        if len(raw_edges) % 2 != 0:
            raise ValueError(f"mesh_from_data flat edges length must be even ({len(raw_edges)} given)")
        pairs = [(raw_edges[i], raw_edges[i + 1]) for i in range(0, len(raw_edges), 2)]
    edges = []
    for ei, pair in enumerate(pairs):
        if len(pair) != 2:
            raise ValueError(f"mesh_from_data edges[{ei}] must be a 2-element pair")
        a, b = _check_idx(pair[0], n_verts, f"edges[{ei}]"), _check_idx(pair[1], n_verts, f"edges[{ei}]")
        if a == b:
            raise ValueError(f"mesh_from_data edges[{ei}] is a self-loop ({a}, {b})")
        edges.append((a, b))
    return edges


def _apply_mirror(verts, edges, faces, axes):
    seen = set()
    for axis in axes:
        if axis in seen:
            continue
        seen.add(axis)
        ax, nv = _AXIS_IDX[axis], len(verts)
        if nv * 2 > MAX_VERTICES or len(faces) * 2 > MAX_FACES:
            raise ValueError("mesh_from_data mirror expansion exceeds topology limits")
        m_verts = [tuple(-c if k == ax else c for k, c in enumerate(pt)) for pt in verts]
        m_edges = [(a + nv, b + nv) for a, b in edges]
        # Reverse winding on mirror reflection to preserve outward face normals.
        m_faces = [tuple(idx + nv for idx in reversed(f)) for f in faces]
        verts, edges, faces = verts + m_verts, edges + m_edges, faces + m_faces
    return verts, edges, faces


def _rot_axis(pt, axis, c, s):
    x, y, z = pt
    if axis == "Z":
        return (x * c - y * s, x * s + y * c, z)
    if axis == "Y":
        return (x * c + z * s, y, -x * s + z * c)
    return (x, y * c - z * s, y * s + z * c)


def _apply_radial(verts, edges, faces, radial):
    count, axis = int(radial["count"]), radial.get("axis", "Z")
    base_v, base_e, base_f, nv = list(verts), list(edges), list(faces), len(verts)
    if nv * count > MAX_VERTICES or len(base_f) * count > MAX_FACES:
        raise ValueError("mesh_from_data radial expansion exceeds topology limits")
    out_v, out_e, out_f = list(base_v), list(base_e), list(base_f)
    for step in range(1, count):
        ang = 2.0 * math.pi * step / count
        c, s, off = math.cos(ang), math.sin(ang), step * nv
        out_v.extend(_rot_axis(pt, axis, c, s) for pt in base_v)
        out_e.extend((a + off, b + off) for a, b in base_e)
        out_f.extend(tuple(idx + off for idx in f) for f in base_f)
    return out_v, out_e, out_f


def _weld_vertices(verts, edges, faces, dist):
    d2, inv, grid, new_verts, remap = dist * dist, 1.0 / dist, {}, [], [0] * len(verts)
    for i, (x, y, z) in enumerate(verts):
        gx, gy, gz = math.floor(x * inv), math.floor(y * inv), math.floor(z * inv)
        found = -1
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for nid in grid.get((gx + dx, gy + dy, gz + dz), ()):
                        nx, ny, nz = new_verts[nid]
                        if (x - nx) ** 2 + (y - ny) ** 2 + (z - nz) ** 2 <= d2:
                            found = nid
                            break
                    if found >= 0:
                        break
                if found >= 0:
                    break
            if found >= 0:
                break
        if found >= 0:
            remap[i] = found
        else:
            nid = len(new_verts)
            new_verts.append((x, y, z))
            grid.setdefault((gx, gy, gz), []).append(nid)
            remap[i] = nid

    seen_e, new_edges = set(), []
    for a, b in edges:
        ra, rb = remap[a], remap[b]
        key = (ra, rb) if ra < rb else (rb, ra)
        if ra != rb and key not in seen_e:
            seen_e.add(key)
            new_edges.append((ra, rb))

    new_faces, collapsed = [], 0
    for f in faces:
        rf = []
        for idx in f:
            r = remap[idx]
            if not rf or rf[-1] != r:
                rf.append(r)
        if len(rf) >= 2 and rf[0] == rf[-1]:
            rf.pop()
        if len(set(rf)) < 3:
            collapsed += 1
        else:
            new_faces.append(tuple(rf))
    return new_verts, new_edges, new_faces, collapsed


def _face_area(verts, face):
    p0, area2 = verts[face[0]], 0.0
    for k in range(1, len(face) - 1):
        p1, p2 = verts[face[k]], verts[face[k + 1]]
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        area2 += math.sqrt((uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + (ux * vy - uy * vx) ** 2)
    return 0.5 * area2


def compute_mesh_stats(verts, edges, faces, *, collapsed_faces=0):
    """Compute topology diagnostics, bounds, and warnings in pure Python."""
    edge_counts, all_edges, degenerate, triangles = {}, set(), int(collapsed_faces), 0
    for a, b in edges:
        all_edges.add((a, b) if a < b else (b, a))
    for f in faces:
        m = len(f)
        triangles += max(0, m - 2)
        if _face_area(verts, f) <= 1e-12:
            degenerate += 1
        for k in range(m):
            a, b = f[k], f[(k + 1) % m]
            key = (a, b) if a < b else (b, a)
            all_edges.add(key)
            edge_counts[key] = edge_counts.get(key, 0) + 1
    boundary = sum(1 for c in edge_counts.values() if c == 1)
    nonmanifold = sum(1 for c in edge_counts.values() if c > 2)
    if verts:
        bounds = [
            [round(min(p[i] for p in verts), 6) for i in range(3)],
            [round(max(p[i] for p in verts), 6) for i in range(3)],
        ]
    else:
        bounds = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    warnings = []
    if nonmanifold > 0:
        warnings.append(f"{nonmanifold} non-manifold edge(s)")
    if faces and boundary > 0:
        warnings.append(f"open shell with {boundary} boundary edge(s)")
    if degenerate > 0:
        warnings.append(f"{degenerate} degenerate/zero-area face(s)")
    if not faces:
        warnings.append("mesh contains no faces (wire/point cloud only)")
    return {
        "vertices": len(verts), "edges": len(all_edges), "faces": len(faces),
        "triangles": triangles, "bounds": bounds, "boundary_edges": boundary,
        "nonmanifold_edges": nonmanifold, "degenerate_faces": degenerate, "warnings": warnings,
    }


_NORM_CACHE_KEYS = ("verts", "faces", "faces_quads", "faces_tris", "edges", "unit_scale", "quantize", "mirror", "radial", "merge_distance")
_NORM_CACHE, _NORM_CACHE_MAX = OrderedDict(), 64
BULK_ARRAY_FIELDS = ("verts", "faces", "faces_quads", "faces_tris", "edges")


def _fast_check_int_seq(seq, hi, max_len, field):
    if not isinstance(seq, list) or len(seq) > max_len:
        raise ValueError(f"operation.parameters.{field} must be a bounded integer list")
    for v in seq:
        if type(v) is not int or v < 0 or v > hi:
            raise ValueError(f"operation.parameters.{field} contains invalid index {v!r}")


def _fast_check_bulk_arrays(raw):
    verts, hi = raw.get("verts"), MAX_INLINE_VERTS - 1
    if not isinstance(verts, list) or not verts:
        raise ValueError("operation.parameters.verts does not match one closed schema")
    if isinstance(verts[0], list):
        if len(verts) > MAX_INLINE_VERTS: raise ValueError("operation.parameters.verts does not match one closed schema")
        for pt in verts:
            if not isinstance(pt, list) or len(pt) != 3: raise ValueError("operation.parameters.verts does not match one closed schema")
            a, b, c = pt
            if (type(a) not in (int, float) or type(b) not in (int, float) or type(c) not in (int, float)
                    or not (math.isfinite(a) and math.isfinite(b) and math.isfinite(c))
                    or abs(a) > MAX_COORD or abs(b) > MAX_COORD or abs(c) > MAX_COORD):
                raise ValueError("operation.parameters.verts does not match one closed schema")
    elif type(verts[0]) in (int, float):
        if not (3 <= len(verts) <= MAX_INLINE_VERTS * 3): raise ValueError("operation.parameters.verts does not match one closed schema")
        for x in verts:
            if type(x) not in (int, float) or not math.isfinite(x) or abs(x) > MAX_COORD:
                raise ValueError("operation.parameters.verts does not match one closed schema")
    else: raise ValueError("operation.parameters.verts does not match one closed schema")
    if (faces := raw.get("faces")) is not None:
        if not isinstance(faces, list) or len(faces) > MAX_INLINE_FACES:
            raise ValueError("operation.parameters.faces does not match one closed schema")
        for f in faces:
            if not isinstance(f, list) or not (3 <= len(f) <= 64): raise ValueError("operation.parameters.faces does not match one closed schema")
            for idx in f:
                if type(idx) is not int or idx < 0 or idx > hi: raise ValueError("operation.parameters.faces does not match one closed schema")
    if raw.get("faces_quads") is not None: _fast_check_int_seq(raw["faces_quads"], hi, MAX_INLINE_FACES * 4, "faces_quads")
    if raw.get("faces_tris") is not None: _fast_check_int_seq(raw["faces_tris"], hi, MAX_INLINE_FACES * 3, "faces_tris")
    if (edges := raw.get("edges")) is not None:
        if not isinstance(edges, list): raise ValueError("operation.parameters.edges does not match one closed schema")
        if edges and isinstance(edges[0], list):
            if len(edges) > MAX_INLINE_EDGES: raise ValueError("operation.parameters.edges does not match one closed schema")
            for pair in edges:
                if not isinstance(pair, list) or len(pair) != 2 or type(pair[0]) is not int or type(pair[1]) is not int or not (0 <= pair[0] <= hi and 0 <= pair[1] <= hi):
                    raise ValueError("operation.parameters.edges does not match one closed schema")
        elif edges:
            if not (2 <= len(edges) <= MAX_INLINE_EDGES * 2): raise ValueError("operation.parameters.edges does not match one closed schema")
            _fast_check_int_seq(edges, hi, MAX_INLINE_EDGES * 2, "edges")


def validate_mesh_from_data_fast(operation, schema, validate_fn):
    """Validate ``mesh_from_data`` envelope via JSON schema and bulk arrays in one tight loop (50x faster)."""
    raw = operation.get("parameters")
    if type(raw) is not dict or "verts" not in raw:
        return validate_fn(operation, schema, "operation")
    _fast_check_bulk_arrays(raw)
    stub = {k: v for k, v in raw.items() if k not in BULK_ARRAY_FIELDS}
    stub["verts"] = [0.0, 0.0, 0.0]
    res = validate_fn(dict(operation, parameters=stub), schema, "operation")
    for k in BULK_ARRAY_FIELDS: res["parameters"][k] = raw.get(k)
    return res


def _canonical_face_key(face):
    m = len(face)
    if m < 3 or len(set(face)) != m:
        return None
    if m == 3:
        a, b, c = face
        return (a, b, c) if a < b < c else tuple(sorted(face))
    min_i = min(range(m), key=face.__getitem__)
    rot = face[min_i:] + face[:min_i]
    return (rot[0],) + rot[:0:-1] if rot[-1] < rot[1] else rot


def _dedupe_faces_canonical(faces):
    seen, kept = set(), []
    for f in faces:
        key = _canonical_face_key(f)
        if key is not None and key not in seen:
            seen.add(key)
            kept.append(f)
    return kept


def _norm_cache_key(params):
    try:
        payload = json.dumps([params.get(k) for k in _NORM_CACHE_KEYS], separators=(",", ":"), sort_keys=True, allow_nan=False)
    except (TypeError, ValueError):
        return None
    return hashlib.blake2b(payload.encode("utf-8"), digest_size=16).digest()


def _copy_stats(stats):
    return {**stats, "bounds": [list(b) for b in stats["bounds"]], "warnings": list(stats["warnings"])}


def normalize_mesh_data(params):
    """Validate and expand raw ``mesh_from_data`` parameters -> ``(verts, edges, faces, stats)``."""
    cache_key = _norm_cache_key(params)
    if cache_key is not None and cache_key in _NORM_CACHE:
        _NORM_CACHE.move_to_end(cache_key)
        c_verts, c_edges, c_faces, c_stats = _NORM_CACHE[cache_key]
        return list(c_verts), list(c_edges), list(c_faces), _copy_stats(c_stats)
    unit_scale = float(params.get("unit_scale", 1.0))
    if not math.isfinite(unit_scale) or unit_scale <= 0.0:
        raise ValueError("mesh_from_data unit_scale must be positive and finite")
    verts = _parse_verts(params["verts"], unit_scale, params.get("quantize"))
    faces = _parse_faces(params, len(verts))
    edges = _parse_edges(params.get("edges"), len(verts))
    if params.get("mirror"):
        verts, edges, faces = _apply_mirror(verts, edges, faces, params["mirror"])
    if params.get("radial"):
        verts, edges, faces = _apply_radial(verts, edges, faces, params["radial"])
    merge_dist, collapsed = float(params.get("merge_distance", 0.0)), 0
    if merge_dist > 0.0:
        verts, edges, faces, collapsed = _weld_vertices(verts, edges, faces, merge_dist)
    faces = _dedupe_faces_canonical(faces)
    if len(verts) > MAX_VERTICES or len(faces) > MAX_FACES:
        raise ValueError("mesh_from_data expanded geometry exceeds topology limits")
    stats = compute_mesh_stats(verts, edges, faces, collapsed_faces=collapsed)
    if stats["edges"] > MAX_EDGES:
        raise ValueError("mesh_from_data expanded edge count exceeds topology limit")
    if cache_key is not None:
        _NORM_CACHE[cache_key] = (tuple(verts), tuple(edges), tuple(faces), _copy_stats(stats))
        if len(_NORM_CACHE) > _NORM_CACHE_MAX:
            _NORM_CACHE.popitem(last=False)
    return verts, edges, faces, stats


def canonical_mesh_from_data(result, _raw):
    """Cross-field pure validation for ``mesh_from_data``."""
    params = result["parameters"]
    scale = params.get("scale")
    if isinstance(scale, list) and any(abs(float(v)) < 1e-6 for v in scale):
        raise ValueError("mesh_from_data scale components must be nonzero")
    normalize_mesh_data(params)


def mesh_from_data_spec_rules():
    return {"mesh_from_data": canonical_mesh_from_data}


def mesh_from_data_references(operation):
    if operation.get("kind") != "mesh_from_data":
        return []
    parent = (operation.get("parameters") or {}).get("parent")
    return [parent] if isinstance(parent, str) and parent.strip() else []


def mesh_from_data_work_counts(kind, params, base_counts):
    if kind != "mesh_from_data":
        return None
    raw_verts = params.get("verts") or []
    nv = len(raw_verts) if (raw_verts and isinstance(raw_verts[0], (list, tuple))) else (len(raw_verts) // 3)
    nf = len(params.get("faces") or ()) + len(params.get("faces_quads") or ()) // 4 + len(params.get("faces_tris") or ()) // 3
    mult = (2 ** len(set(params.get("mirror") or ()))) * (int(params["radial"]["count"]) if params.get("radial") else 1)
    v = min(MAX_VERTICES, max(1, nv * mult))
    f = min(MAX_FACES, max(0, nf * mult))
    return v, min(MAX_EDGES, max(v, f * 2)), f
