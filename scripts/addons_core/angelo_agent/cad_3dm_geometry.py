# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenNURBS (.3dm) v2-v8 object table & class geometry decoders (ON_Mesh, ON_NurbsCurve, ON_PointCloud, ON_Brep)."""

import math
import struct

from .cad_3dm_chunks import (
    TCODE_ENDOFFILE,
    TCODE_ENDOFFILE_GOO,
    TCODE_ENDOFTABLE,
    TCODE_OBJECT_RECORD_END,
    _ANONYMOUS_CHUNK_TCODES,
    _CLASS_DATA_TCODES,
    _CLASS_END_TCODES,
    _CLASS_UUID_TCODES,
    _OBJECT_RECORD_TCODES,
    _OBJECT_RECORD_TYPE_TCODES,
    _OBJECT_TABLE_TCODES,
    _OBJ_TYPE_TO_CLASS,
    _OPENNURBS_CLASS_TCODES,
    _decode_on_uuid,
    _read_3dm_chunk,
    _read_on_array,
    _read_on_buffer,
    _skip_3dm_start_section,
    inspect_3dm_header,
)
from .cad_nurbs_eval import eval_nurbs_curve, eval_nurbs_surface


def _parse_on_mesh_payload(buf, start, end, is_64bit, scale):
    """Parse OpenNURBS ON_Mesh binary class data (m_V float32/float64 vertices + m_F int32x4 faces)."""
    pos = start
    if pos >= end:
        return [], []
    # Optional wrapping TCODE_ANONYMOUS_CHUNK
    if pos + 8 <= end:
        tc_peek = struct.unpack_from("<I", buf, pos)[0]
        if tc_peek in _ANONYMOUS_CHUNK_TCODES:
            ch = _read_3dm_chunk(buf, pos, end, is_64bit)
            if ch is not None and not ch[1]:
                return _parse_on_mesh_payload(buf, ch[3], ch[4], is_64bit, scale)

    ver_byte = buf[pos]
    major = ver_byte >> 4
    pos += 1
    if major < 1 or major > 4:
        return [], []

    v_raw, nv, pos = _read_on_array(buf, pos, end, 12)
    if v_raw is None or nv <= 0:
        return [], []
    verts = []
    for i in range(nv):
        x, y, z = struct.unpack_from("<fff", v_raw, i * 12)
        pt = (x * scale, y * scale, z * scale)
        if not all(math.isfinite(c) for c in pt):
            return [], []
        verts.append(pt)

    f_raw, nf, pos = _read_on_array(buf, pos, end, 16)
    faces = []
    if f_raw is not None and nf > 0:
        for j in range(nf):
            a, b, c, d = struct.unpack_from("<iiii", f_raw, j * 16)
            if 0 <= a < nv and 0 <= b < nv and 0 <= c < nv:
                if d < 0 or d == c or d >= nv:
                    faces.append([a, b, c])
                else:
                    faces.append([a, b, c, d])
    return verts, faces


def _parse_on_nurbs_curve_payload(buf, start, end, is_64bit, scale, n_samples=24):
    """Parse OpenNURBS ON_NurbsCurve binary class data into sampled (verts, edges)."""
    pos = start
    if pos + 25 > end:
        return [], []
    ver_byte = buf[pos]
    major = ver_byte >> 4
    pos += 1
    if major < 1 or major > 4:
        return [], []
    dim, is_rat, order, cv_count, _res1, _res2 = struct.unpack_from("<iiiiii", buf, pos)
    pos += 24
    if not (2 <= dim <= 3 and is_rat in (0, 1) and 2 <= order <= 32 and order <= cv_count <= 100000):
        return [], []
    knot_count = order + cv_count - 2
    cv_dim = dim + (1 if is_rat else 0)

    # Read knot vector (supports both fixed ReadDouble and count-prefixed ReadArray)
    k_raw, next_pos = _read_on_buffer(buf, pos, end, knot_count * 8)
    if k_raw is None:
        k_raw, kc_read, next_pos = _read_on_array(buf, pos, end, 8)
        if k_raw is None or kc_read != knot_count:
            return [], []
    pos = next_pos
    on_knots = list(struct.unpack_from(f"<{knot_count}d", k_raw, 0))
    if not all(math.isfinite(k) for k in on_knots):
        return [], []
    full_knots = [on_knots[0]] + on_knots + [on_knots[-1]]

    # Read CV array (double precision, homogeneous when is_rat == 1)
    cv_raw, next_pos = _read_on_buffer(buf, pos, end, cv_count * cv_dim * 8)
    if cv_raw is None:
        cv_raw, cv_read, next_pos = _read_on_array(buf, pos, end, 8)
        if cv_raw is None or cv_read != cv_count * cv_dim:
            return [], []
    floats = struct.unpack_from(f"<{cv_count * cv_dim}d", cv_raw, 0)
    if not all(math.isfinite(x) for x in floats):
        return [], []

    cpts, weights = [], []
    for i in range(cv_count):
        base = i * cv_dim
        w = floats[base + dim] if is_rat else 1.0
        if abs(w) <= 1e-12:
            w = 1.0
        inv_w = (1.0 / w) if is_rat else 1.0
        x = floats[base] * inv_w * scale
        y = floats[base + 1] * inv_w * scale
        z = (floats[base + 2] * inv_w * scale) if dim == 3 else 0.0
        cpts.append((x, y, z))
        weights.append(w)

    sampled = eval_nurbs_curve(cpts, weights, full_knots, order - 1, n_samples=max(n_samples, cv_count * 3))
    edges = [(k, k + 1) for k in range(len(sampled) - 1)]
    return sampled, edges


def _parse_on_nurbs_surface_payload(buf, start, end, scale):
    """Parse OpenNURBS ON_NurbsSurface binary class data into (verts, faces)."""
    pos = start
    if pos + 33 > end:
        return [], []
    ver_byte = buf[pos]
    if (ver_byte >> 4) < 1 or (ver_byte >> 4) > 4:
        return [], []
    pos += 1
    dim, is_rat, ord0, ord1, cv0, cv1, _r1, _r2 = struct.unpack_from("<iiiiiiii", buf, pos)
    pos += 32
    if not (dim == 3 and is_rat in (0, 1) and 2 <= ord0 <= 16 and 2 <= ord1 <= 16
            and ord0 <= cv0 <= 200 and ord1 <= cv1 <= 200):
        return [], []
    kc0, kc1 = ord0 + cv0 - 2, ord1 + cv1 - 2
    cv_dim = dim + (1 if is_rat else 0)
    k0_raw, pos = _read_on_buffer(buf, pos, end, kc0 * 8)
    if k0_raw is None:
        return [], []
    k1_raw, pos = _read_on_buffer(buf, pos, end, kc1 * 8)
    if k1_raw is None:
        return [], []
    cv_raw, pos = _read_on_buffer(buf, pos, end, cv0 * cv1 * cv_dim * 8)
    if cv_raw is None:
        return [], []
    k0 = list(struct.unpack_from(f"<{kc0}d", k0_raw, 0))
    k1 = list(struct.unpack_from(f"<{kc1}d", k1_raw, 0))
    floats = struct.unpack_from(f"<{cv0 * cv1 * cv_dim}d", cv_raw, 0)
    if not all(math.isfinite(x) for x in k0 + k1 + list(floats)):
        return [], []
    grid_pts, grid_w = [], []
    for i in range(cv0):
        rp, rw = [], []
        for j in range(cv1):
            base = (i * cv1 + j) * cv_dim
            w = floats[base + 3] if is_rat else 1.0
            inv_w = (1.0 / w) if (is_rat and abs(w) > 1e-12) else 1.0
            rp.append((floats[base] * inv_w * scale, floats[base + 1] * inv_w * scale, floats[base + 2] * inv_w * scale))
            rw.append(w)
        grid_pts.append(rp)
        grid_w.append(rw)
    return eval_nurbs_surface(
        grid_pts, grid_w,
        [k0[0]] + k0 + [k0[-1]],
        [k1[0]] + k1 + [k1[-1]],
        ord0 - 1, ord1 - 1,
    )


def _parse_on_pointcloud_payload(buf, start, end, scale):
    """Parse OpenNURBS ON_PointCloud (chunk version + ON_3dPointArray)."""
    pos = start
    if pos + 5 > end:
        return []
    ver_byte = buf[pos]
    if (ver_byte >> 4) < 1 or (ver_byte >> 4) > 4:
        return []
    pos += 1
    p_raw, np_cnt, _ = _read_on_array(buf, pos, end, 24)
    if p_raw is None or np_cnt <= 0:
        return []
    pts = []
    for i in range(np_cnt):
        x, y, z = struct.unpack_from("<ddd", p_raw, i * 24)
        pt = (x * scale, y * scale, z * scale)
        if not all(math.isfinite(c) for c in pt):
            return []
        pts.append(pt)
    return pts


def _parse_on_polyline_payload(buf, start, end, scale):
    pts = _parse_on_pointcloud_payload(buf, start, end, scale)
    edges = [(k, k + 1) for k in range(len(pts) - 1)]
    return pts, edges


def _parse_on_line_payload(buf, start, end, scale):
    if start + 49 > end:
        return [], []
    x0, y0, z0, x1, y1, z1 = struct.unpack_from("<dddddd", buf, start + 1)
    vals = (x0 * scale, y0 * scale, z0 * scale, x1 * scale, y1 * scale, z1 * scale)
    if not all(math.isfinite(c) for c in vals):
        return [], []
    return [vals[:3], vals[3:]], [(0, 1)]


def _parse_on_brep_payload(buf, start, end, is_64bit, scale, depth=0):
    """Parse OpenNURBS ON_Brep class data: embedded render meshes, surfaces, 3D edge curves & vertices."""
    if depth > 6 or start >= end:
        return [], [], []
    verts, faces, edges = [], [], []
    pos = start
    if pos < end and 1 <= (buf[pos] >> 4) <= 4:
        pos += 1
    # Walk sub-chunks inside ON_Brep (TCODE_ANONYMOUS_CHUNK wrappers, nested TCODE_OPENNURBS_CLASS geometry)
    while pos + 8 <= end:
        ch = _read_3dm_chunk(buf, pos, end, is_64bit)
        if ch is None:
            break
        tc, is_short, _val, p_start, p_end, next_pos = ch
        if next_pos <= pos:
            break
        pos = next_pos
        if is_short:
            if tc in (TCODE_ENDOFTABLE, TCODE_OBJECT_RECORD_END) or tc in _CLASS_END_TCODES:
                break
            continue
        if tc in _OPENNURBS_CLASS_TCODES:
            cv, cf, ce = _parse_3dm_class_chunk(buf, p_start, p_end, is_64bit, scale, rec_type=0, depth=depth + 1)
            if cv:
                b = len(verts)
                verts.extend(cv)
                faces.extend([[vi + b for vi in f] for f in cf])
                edges.extend([(a + b, c + b) for a, c in ce])
        elif tc in _ANONYMOUS_CHUNK_TCODES:
            # First check for nested class/chunk hierarchy inside anonymous chunk
            sv, sf, se = _parse_on_brep_payload(buf, p_start, p_end, is_64bit, scale, depth=depth + 1)
            if sv:
                b = len(verts)
                verts.extend(sv)
                faces.extend([[vi + b for vi in f] for f in sf])
                edges.extend([(a + b, c + b) for a, c in se])
            else:
                # Direct compact B-rep vertex array (uint8 ver + ON_3dPointArray + optional edge pairs)
                bpts = _parse_on_pointcloud_payload(buf, p_start, p_end, scale)
                if bpts:
                    b = len(verts)
                    verts.extend(bpts)
    return verts, faces, edges


def _parse_3dm_class_chunk(buf, start, end, is_64bit, scale, rec_type=0, depth=0, segs=32):
    """Parse TCODE_OPENNURBS_CLASS -> CLASS_UUID + CLASS_DATA into (verts, faces, edges)."""
    if depth > 8:
        return [], [], []
    cls_name = _OBJ_TYPE_TO_CLASS.get(rec_type)
    verts, faces, edges = [], [], []
    pos = start
    while pos + 8 <= end:
        ch = _read_3dm_chunk(buf, pos, end, is_64bit)
        if ch is None:
            break
        tc, is_short, _val, p_start, p_end, next_pos = ch
        if next_pos <= pos:
            break
        pos = next_pos
        if is_short:
            if tc in _CLASS_END_TCODES:
                break
            continue
        if tc in _CLASS_UUID_TCODES and (p_end - p_start) >= 16:
            decoded = _decode_on_uuid(buf[p_start:p_start + 16])
            if decoded:
                cls_name = decoded
        elif tc in _CLASS_DATA_TCODES:
            if cls_name == "ON_Mesh":
                mv, mf = _parse_on_mesh_payload(buf, p_start, p_end, is_64bit, scale)
                if mv:
                    b = len(verts)
                    verts.extend(mv)
                    faces.extend([[vi + b for vi in f] for f in mf])
            elif cls_name == "ON_NurbsCurve":
                cv, ce = _parse_on_nurbs_curve_payload(buf, p_start, p_end, is_64bit, scale, n_samples=max(8, int(segs)))
                if cv:
                    b = len(verts)
                    verts.extend(cv)
                    edges.extend([(a + b, c + b) for a, c in ce])
            elif cls_name == "ON_NurbsSurface":
                sv, sf = _parse_on_nurbs_surface_payload(buf, p_start, p_end, scale)
                if sv:
                    b = len(verts)
                    verts.extend(sv)
                    faces.extend([[vi + b for vi in f] for f in sf])
            elif cls_name == "ON_PolylineCurve":
                cv, ce = _parse_on_polyline_payload(buf, p_start, p_end, scale)
                if cv:
                    b = len(verts)
                    verts.extend(cv)
                    edges.extend([(a + b, c + b) for a, c in ce])
            elif cls_name == "ON_LineCurve":
                cv, ce = _parse_on_line_payload(buf, p_start, p_end, scale)
                if cv:
                    b = len(verts)
                    verts.extend(cv)
                    edges.extend([(a + b, c + b) for a, c in ce])
            elif cls_name == "ON_PointCloud":
                pv = _parse_on_pointcloud_payload(buf, p_start, p_end, scale)
                if pv:
                    verts.extend(pv)
            elif cls_name in ("ON_Brep", "ON_Extrusion"):
                bv, bf, be = _parse_on_brep_payload(buf, p_start, p_end, is_64bit, scale, depth=depth + 1)
                if bv:
                    b = len(verts)
                    verts.extend(bv)
                    faces.extend([[vi + b for vi in f] for f in bf])
                    edges.extend([(a + b, c + b) for a, c in be])
    return verts, faces, edges


def _parse_3dm_object_record(buf, start, end, is_64bit, scale, segs=32):
    """Parse one TCODE_OBJECT_RECORD chunk -> (verts, faces, edges)."""
    verts, faces, edges = [], [], []
    rec_type = 0
    pos = start
    while pos + 8 <= end:
        ch = _read_3dm_chunk(buf, pos, end, is_64bit)
        if ch is None:
            break
        tc, is_short, val, p_start, p_end, next_pos = ch
        if next_pos <= pos:
            break
        pos = next_pos
        if is_short:
            if tc in _OBJECT_RECORD_TYPE_TCODES:
                rec_type = int(val)
            elif tc == TCODE_OBJECT_RECORD_END:
                break
            continue
        if tc in _OPENNURBS_CLASS_TCODES:
            cv, cf, ce = _parse_3dm_class_chunk(buf, p_start, p_end, is_64bit, scale, rec_type=rec_type, segs=segs)
            if cv:
                b = len(verts)
                verts.extend(cv)
                faces.extend([[vi + b for vi in f] for f in cf])
                edges.extend([(a + b, c + b) for a, c in ce])
        elif tc in _CLASS_DATA_TCODES and rec_type:
            # Direct CLASS_DATA inside OBJECT_RECORD without wrapper
            cv, cf, ce = _parse_3dm_class_chunk(buf, pos - (next_pos - (p_start - (12 if is_64bit else 8))), next_pos, is_64bit, scale, rec_type=rec_type, segs=segs)
            if cv:
                b = len(verts)
                verts.extend(cv)
                faces.extend([[vi + b for vi in f] for f in cf])
                edges.extend([(a + b, c + b) for a, c in ce])
    return verts, faces, edges


def _parse_opennurbs_3dm_chunks(raw_bytes, scale, segs=32):
    """Walk real OpenNURBS binary .3dm v2-v8 chunk hierarchy into (verts, faces, edges)."""
    info = inspect_3dm_header(raw_bytes)
    if not info:
        return [], [], []
    is_64bit = info["is_64bit"]
    end = len(raw_bytes)
    pos = _skip_3dm_start_section(raw_bytes, info["body_offset"], end, is_64bit)
    verts, faces, edges = [], [], []

    while pos + 8 <= end:
        ch = _read_3dm_chunk(raw_bytes, pos, end, is_64bit)
        if ch is None:
            break
        tc, is_short, _val, p_start, p_end, next_pos = ch
        if next_pos <= pos:
            break
        pos = next_pos
        if tc in (TCODE_ENDOFFILE, TCODE_ENDOFFILE_GOO):
            break
        if is_short:
            continue
        if tc in _OBJECT_TABLE_TCODES:
            tpos = p_start
            while tpos + 8 <= p_end:
                rch = _read_3dm_chunk(raw_bytes, tpos, p_end, is_64bit)
                if rch is None:
                    break
                rtc, rshort, _rval, rp_start, rp_end, rnext = rch
                if rnext <= tpos:
                    break
                tpos = rnext
                if rshort:
                    if rtc == TCODE_ENDOFTABLE:
                        break
                    continue
                if rtc in _OBJECT_RECORD_TCODES:
                    rv, rf, re_list = _parse_3dm_object_record(raw_bytes, rp_start, rp_end, is_64bit, scale, segs=segs)
                    if rv:
                        b = len(verts)
                        verts.extend(rv)
                        faces.extend([[vi + b for vi in f] for f in rf])
                        edges.extend([(a + b, c + b) for a, c in re_list])
        elif tc in _OBJECT_RECORD_TCODES:
            rv, rf, re_list = _parse_3dm_object_record(raw_bytes, p_start, p_end, is_64bit, scale, segs=segs)
            if rv:
                b = len(verts)
                verts.extend(rv)
                faces.extend([[vi + b for vi in f] for f in rf])
                edges.extend([(a + b, c + b) for a, c in re_list])
    return verts, faces, edges
