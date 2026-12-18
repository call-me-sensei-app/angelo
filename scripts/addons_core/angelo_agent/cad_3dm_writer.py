# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenNURBS (.3dm) v4-v8 binary writer for meshes, NURBS curves, point clouds & B-reps."""

import struct
import zlib

from .cad_3dm_chunks import (
    ON_UUID_BREP,
    ON_UUID_MESH,
    ON_UUID_NURBS_CURVE,
    ON_UUID_POINT_CLOUD,
    TCODE_ANONYMOUS_CHUNK,
    TCODE_COMMENTBLOCK,
    TCODE_CRC,
    TCODE_ENDOFFILE,
    TCODE_ENDOFTABLE,
    TCODE_OBJECT_RECORD,
    TCODE_OBJECT_RECORD_END,
    TCODE_OBJECT_RECORD_TYPE,
    TCODE_OBJECT_TABLE,
    TCODE_OPENNURBS_CLASS,
    TCODE_OPENNURBS_CLASS_DATA,
    TCODE_OPENNURBS_CLASS_END,
    TCODE_OPENNURBS_CLASS_UUID,
    TCODE_SHORT,
)
from .cad_nurbs_eval import _norm_knots


def _pack_3dm_chunk(tcode, payload, is_64bit):
    """Pack a single OpenNURBS binary long chunk (appending CRC32 when TCODE_CRC bit is set)."""
    body = payload + struct.pack("<I", zlib.crc32(payload) & 0xFFFFFFFF) if (tcode & TCODE_CRC) else payload
    if is_64bit:
        return struct.pack("<Iq", tcode, len(body)) + body
    return struct.pack("<II", tcode, len(body)) + body


def _pack_3dm_short_chunk(tcode, value=0):
    return struct.pack("<Ii", tcode | TCODE_SHORT, int(value))


def _pack_on_buffer(raw_bytes, compress=False):
    if not raw_bytes:
        return b""
    if compress:
        crc = zlib.crc32(raw_bytes) & 0xFFFFFFFF
        comp = zlib.compress(raw_bytes, level=6)
        return struct.pack("<IIB", len(raw_bytes), crc, 1) + comp
    return raw_bytes


def _pack_on_array(count, raw_bytes, compress=False):
    return struct.pack("<i", int(count)) + _pack_on_buffer(raw_bytes, compress=compress)


def _wrap_3dm_object_record(obj_type, class_uuid, class_data, is_64bit,
                            record_tcode=TCODE_OBJECT_RECORD):
    cls_body = (
        _pack_3dm_chunk(TCODE_OPENNURBS_CLASS_UUID, class_uuid.bytes_le, is_64bit)
        + _pack_3dm_chunk(TCODE_OPENNURBS_CLASS_DATA, class_data, is_64bit)
        + _pack_3dm_short_chunk(TCODE_OPENNURBS_CLASS_END, 0)
    )
    rec_body = (
        _pack_3dm_short_chunk(TCODE_OBJECT_RECORD_TYPE, obj_type)
        + _pack_3dm_chunk(TCODE_OPENNURBS_CLASS, cls_body, is_64bit)
        + _pack_3dm_short_chunk(TCODE_OBJECT_RECORD_END, 0)
    )
    return _pack_3dm_chunk(record_tcode, rec_body, is_64bit)


def write_3dm_binary(meshes=(), curves=(), point_clouds=(), breps=(),
                     version=70, compress=False, comment="Angelo OpenNURBS 3DM Export",
                     table_tcode=TCODE_OBJECT_TABLE, record_tcode=TCODE_OBJECT_RECORD):
    """Serialize meshes, NURBS curves, point clouds & B-reps into a standards-compliant binary OpenNURBS .3dm file."""
    ver_int = int(version)
    is_64bit = ver_int >= 5
    hdr = f"3D Geometry File Format {ver_int:8d}".encode("ascii")
    if len(hdr) != 32:
        hdr = hdr[:32].ljust(32, b" ")
    out = bytearray(hdr)

    # Start section comment block (OpenNURBS uses 4-byte length for TCODE_COMMENTBLOCK)
    c_bytes = (str(comment) + "\x00").encode("ascii", errors="replace")
    out.extend(struct.pack("<II", TCODE_COMMENTBLOCK, len(c_bytes)))
    out.extend(c_bytes)

    table_buf = bytearray()

    for verts, faces in meshes:
        v_raw = b"".join(struct.pack("<fff", float(p[0]), float(p[1]), float(p[2])) for p in verts)
        f_chunks = []
        for f in faces:
            if len(f) == 3:
                f_chunks.append(struct.pack("<iiii", int(f[0]), int(f[1]), int(f[2]), int(f[2])))
            elif len(f) >= 4:
                f_chunks.append(struct.pack("<iiii", int(f[0]), int(f[1]), int(f[2]), int(f[3])))
        f_raw = b"".join(f_chunks)
        mesh_data = (
            bytes([0x10])
            + _pack_on_array(len(verts), v_raw, compress=compress)
            + _pack_on_array(len(f_chunks), f_raw, compress=compress)
        )
        table_buf.extend(_wrap_3dm_object_record(32, ON_UUID_MESH, mesh_data, is_64bit, record_tcode=record_tcode))

    for curve in curves:
        cpts = list(curve["ctrl_pts"])
        n = len(cpts)
        if n < 2:
            continue
        deg = max(1, min(int(curve.get("degree", 3)), n - 1))
        order = deg + 1
        weights = curve.get("weights")
        is_rat = 1 if (weights and len(weights) == n and any(abs(float(w) - 1.0) > 1e-9 for w in weights)) else 0
        full_knots = _norm_knots(curve.get("knots"), n, deg)
        on_knots = full_knots[1:-1]  # OpenNURBS omits the 2 superfluous end knots
        k_raw = struct.pack(f"<{len(on_knots)}d", *(float(k) for k in on_knots))
        cv_vals = []
        for idx, pt in enumerate(cpts):
            if is_rat:
                w = float(weights[idx])
                cv_vals.extend((float(pt[0]) * w, float(pt[1]) * w, float(pt[2]) * w, w))
            else:
                cv_vals.extend((float(pt[0]), float(pt[1]), float(pt[2])))
        cv_raw = struct.pack(f"<{len(cv_vals)}d", *cv_vals)
        curve_data = (
            bytes([0x10])
            + struct.pack("<iiiiii", 3, is_rat, order, n, 0, 0)
            + _pack_on_buffer(k_raw, compress=compress)
            + _pack_on_buffer(cv_raw, compress=compress)
        )
        table_buf.extend(_wrap_3dm_object_record(4, ON_UUID_NURBS_CURVE, curve_data, is_64bit, record_tcode=record_tcode))

    for pts in point_clouds:
        p_raw = b"".join(struct.pack("<ddd", float(p[0]), float(p[1]), float(p[2])) for p in pts)
        pc_data = bytes([0x10]) + _pack_on_array(len(pts), p_raw, compress=compress)
        table_buf.extend(_wrap_3dm_object_record(2, ON_UUID_POINT_CLOUD, pc_data, is_64bit, record_tcode=record_tcode))

    for brep in breps:
        sub = bytearray([0x10])
        for bverts, bfaces in brep.get("meshes", ()):
            v_raw = b"".join(struct.pack("<fff", float(p[0]), float(p[1]), float(p[2])) for p in bverts)
            f_chunks = [
                struct.pack("<iiii", int(f[0]), int(f[1]), int(f[2]), int(f[3] if len(f) >= 4 else f[2]))
                for f in bfaces if len(f) >= 3
            ]
            m_data = (
                bytes([0x10])
                + _pack_on_array(len(bverts), v_raw, compress=compress)
                + _pack_on_array(len(f_chunks), b"".join(f_chunks), compress=compress)
            )
            cls_body = (
                _pack_3dm_chunk(TCODE_OPENNURBS_CLASS_UUID, ON_UUID_MESH.bytes_le, is_64bit)
                + _pack_3dm_chunk(TCODE_OPENNURBS_CLASS_DATA, m_data, is_64bit)
                + _pack_3dm_short_chunk(TCODE_OPENNURBS_CLASS_END, 0)
            )
            sub.extend(_pack_3dm_chunk(TCODE_OPENNURBS_CLASS, cls_body, is_64bit))
        if brep.get("vertices"):
            bpts = brep["vertices"]
            p_raw = b"".join(struct.pack("<ddd", float(p[0]), float(p[1]), float(p[2])) for p in bpts)
            v_chunk = bytes([0x10]) + _pack_on_array(len(bpts), p_raw, compress=compress)
            sub.extend(_pack_3dm_chunk(TCODE_ANONYMOUS_CHUNK, v_chunk, is_64bit))
        table_buf.extend(_wrap_3dm_object_record(16, ON_UUID_BREP, bytes(sub), is_64bit, record_tcode=record_tcode))

    table_buf.extend(_pack_3dm_short_chunk(TCODE_ENDOFTABLE, 0))
    out.extend(_pack_3dm_chunk(table_tcode, bytes(table_buf), is_64bit))

    eof_payload = struct.pack("<q" if is_64bit else "<I", len(out) + (20 if is_64bit else 12))
    out.extend(_pack_3dm_chunk(TCODE_ENDOFFILE, eof_payload, is_64bit))
    return bytes(out)
