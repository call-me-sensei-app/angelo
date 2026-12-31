# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python + NumPy Ogawa v1 Alembic writer & independent verifier for UE5 Groom v1.5 (zero bpy).

Writes static non-periodic linear ``AbcGeom_Curve_v2`` archives under ``AbcGeom_Xform_v3`` with exact
UE5 Groom v1.5 ``.arbGeomParams`` types and scopes that Blender's built-in C++ Alembic exporter cannot
emit natively (``int16_t`` version tags, 3-float ``C3f`` ``groom_color`` without RGBA bloat, un-swizzled
``V2f`` ``groom_root_uv``, ``int32_t`` ``groom_group_id`` and ``groom_guide``, and ``float32_t`` vertex
``groom_width`` diameters). Includes an independent read-only Ogawa binary parser ``inspect_ogawa_groom``.
"""

import hashlib
import os
import struct
import tempfile
from datetime import datetime, timezone

import numpy as np

from .groom_abc_inspect import OGAWA_MAGIC, POD_NAMES, inspect_ogawa_groom  # noqa: F401

OGAWA_FROZEN = 0xFF
OGAWA_VERSION = 1
ABC_ARCHIVE_VERSION = 0
ABC_FILE_VERSION = 10803  # Alembic 1.8.3

# Alembic PlainOldDataType (POD) codes.
POD_BOOL = 0
POD_UINT8 = 1
POD_INT8 = 2
POD_UINT16 = 3
POD_INT16 = 4
POD_UINT32 = 5
POD_INT32 = 6
POD_UINT64 = 7
POD_INT64 = 8
POD_FLOAT16 = 9
POD_FLOAT32 = 10
POD_FLOAT64 = 11
POD_STRING = 12

COORD_PRESETS = ("ALEMBIC_YUP_CM", "UE5_ZUP_CM", "BLENDER_ZUP_M")


def _hash16(payload):
    """Deterministic 16-byte sample key matching Ogawa's 128-bit digest slot."""
    return hashlib.md5(payload).digest()


def _hash32(*parts):
    """Deterministic 32-byte object/data hash pair."""
    h1 = hashlib.md5(b"".join(parts)).digest()
    h2 = hashlib.md5(b"child:" + b"".join(parts)).digest()
    return h1 + h2


class _OgawaStream:
    """Append-only Ogawa binary stream supporting frozen DATA and GROUP nodes."""

    def __init__(self):
        self._buf = bytearray(16)  # Reserve 16-byte Ogawa file header.
        self._metas = [""]
        self._meta_map = {"": 0}

    def meta_index(self, meta_str):
        s = str(meta_str or "")
        idx = self._meta_map.get(s)
        if idx is not None:
            return idx
        idx = len(self._metas)
        self._metas.append(s)
        self._meta_map[s] = idx
        return idx

    def write_data(self, raw_bytes):
        if not raw_bytes:
            return (1 << 63)  # Empty data sentinel.
        off = len(self._buf)
        self._buf.extend(struct.pack("<Q", len(raw_bytes)))
        self._buf.extend(raw_bytes)
        return off | (1 << 63)

    def write_group(self, child_refs):
        if not child_refs:
            return 0  # Empty group sentinel.
        off = len(self._buf)
        self._buf.extend(struct.pack("<Q", len(child_refs)))
        for ref in child_refs:
            self._buf.extend(struct.pack("<Q", int(ref)))
        return off

    def encode_metadata_table(self):
        out = bytearray()
        for s in self._metas[1:]:
            b = s.encode("utf-8")
            if len(b) > 255:
                raise ValueError(f"Ogawa indexed metadata entry exceeds 255 bytes: {s[:40]!r}")
            out.append(len(b))
            out.extend(b)
        return bytes(out)

    def finalize(self, root_group_ref):
        header = (
            OGAWA_MAGIC
            + bytes((OGAWA_FROZEN,))
            + struct.pack(">H", OGAWA_VERSION)
            + struct.pack("<Q", int(root_group_ref))
        )
        self._buf[:16] = header
        return bytes(self._buf)


def _pack_size_hint(values):
    mx = max(values) if values else 0
    if mx <= 0xFF:
        return 0, "<B"
    if mx <= 0xFFFF:
        return 1, "<H"
    return 2, "<I"


def _encode_prop_header(name, ptype, pod, extent, n_samples, meta_idx, *,
                        is_homogenous=True, scalar_like=False):
    """Encode an Alembic Ogawa PropertyHeader entry (static 0 or 1 sample, ts=0)."""
    nb = name.encode("utf-8")
    vals = [len(nb)]
    if ptype != 0:
        vals.append(int(n_samples))
    size_hint, fmt = _pack_size_hint(vals)
    eff_type = 3 if (ptype == 2 and scalar_like) else int(ptype)
    info = (eff_type & 0x3) | ((size_hint & 0x3) << 2)
    if ptype != 0:
        info |= ((int(pod) & 0xF) << 4)
        if is_homogenous:
            info |= (1 << 10)
        if n_samples > 0:
            info |= (1 << 11)  # firstChanged == lastChanged == 0 (single static sample)
        info |= ((int(extent) & 0xFF) << 12)
    if meta_idx < 0xFF:
        info |= ((int(meta_idx) & 0xFF) << 20)
    else:
        info |= (0xFF << 20)
    out = bytearray(struct.pack("<I", info))
    if ptype != 0:
        out.extend(struct.pack(fmt, int(n_samples)))
    out.extend(struct.pack(fmt, len(nb)))
    out.extend(nb)
    return bytes(out)


def _write_scalar_prop(st, name, pod, extent, raw_bytes, meta_str="", is_homogenous=True):
    sample_ref = st.write_data(_hash16(raw_bytes) + raw_bytes)
    grp_ref = st.write_group([sample_ref])
    hdr = _encode_prop_header(name, 1, pod, extent, 1, st.meta_index(meta_str), is_homogenous=is_homogenous)
    return grp_ref, hdr


def _write_array_prop(st, name, pod, extent, raw_bytes, meta_str="",
                      is_homogenous=True, scalar_like=False, n_samples=1):
    if n_samples == 0:
        grp_ref = st.write_group([1 << 63, 1 << 63])
    else:
        sample_ref = st.write_data(_hash16(raw_bytes) + raw_bytes)
        dims_ref = 1 << 63  # Empty dims -> 1D array inferred from byte size.
        grp_ref = st.write_group([sample_ref, dims_ref])
    hdr = _encode_prop_header(
        name, 2, pod, extent, n_samples, st.meta_index(meta_str),
        is_homogenous=is_homogenous, scalar_like=scalar_like,
    )
    return grp_ref, hdr


def _write_compound_prop(st, name, children, meta_str=""):
    refs = [r for r, _ in children]
    hdr_blob = b"".join(h for _, h in children)
    refs.append(st.write_data(hdr_blob))
    grp_ref = st.write_group(refs)
    hdr = _encode_prop_header(name, 0, 0, 0, 0, st.meta_index(meta_str), is_homogenous=False)
    return grp_ref, hdr


def _transform_points_and_widths(points, widths, coord_preset="ALEMBIC_YUP_CM",
                                 ue5_scale=1.0, ue5_offset_cm=(0.0, 0.0, 0.0)):
    """Convert Blender Z-up meters ``(N, 3)`` + diameter ``(N,)`` into target Alembic coordinates."""
    pts = np.asarray(points, dtype=np.float64)
    w = np.asarray(widths, dtype=np.float64)
    sc = float(ue5_scale)
    off = np.asarray(ue5_offset_cm, dtype=np.float64).reshape(3)
    preset = str(coord_preset or "ALEMBIC_YUP_CM").upper()
    if preset == "ALEMBIC_YUP_CM":
        scale_f = 100.0 * sc
        out_p = np.column_stack([pts[:, 0], pts[:, 2], -pts[:, 1]]) * scale_f + off[None, :]
        out_w = w * scale_f
    elif preset == "UE5_ZUP_CM":
        scale_f = 100.0 * sc
        out_p = np.column_stack([pts[:, 0], -pts[:, 1], pts[:, 2]]) * scale_f + off[None, :]
        out_w = w * scale_f
    elif preset == "BLENDER_ZUP_M":
        scale_f = sc
        out_p = np.column_stack([pts[:, 0], pts[:, 2], -pts[:, 1]]) * scale_f + (off * 0.01)[None, :]
        out_w = w * scale_f
    else:
        raise ValueError(f"Unsupported coord_preset: {coord_preset!r}")
    return out_p.astype("<f4"), np.maximum(out_w, 1e-6).astype("<f4")


from .studios.anyhair.cubic_tessellate import tessellate_cubic_strands_5um


def write_ue5_groom_abc(filepath, strands_points, curve_counts, *,
                        groom_name="Angelo_Groom",
                        groom_group_id=None,
                        groom_guide=None,
                        groom_root_uv=None,
                        groom_width=None,
                        groom_color=None,
                        coord_preset="ALEMBIC_YUP_CM",
                        ue5_scale=1.0,
                        ue5_offset_cm=(0.0, 0.0, 0.0),
                        export_groups=None,
                        cubic_bezier=False,
                        verify=False):
    """Write a UE5 Groom v1.5 compliant Ogawa Alembic ``.abc`` archive atomically.

    Args:
        filepath: Destination ``.abc`` file path.
        strands_points: ``(TotalPoints, 3)`` Blender world-space positions in meters.
        curve_counts: ``(NumCurves,)`` integer point count per curve (each >= 2).
        groom_group_id: Optional ``(NumCurves,)`` int32 UE5 group IDs (0..4).
        groom_guide: Optional ``(NumCurves,)`` int32 guide flags (0 or 1).
        groom_root_uv: Optional ``(NumCurves, 2)`` float32 root UVs in ``[0, 1]``.
        groom_width: Optional ``(TotalPoints,)`` float32 strand **diameters** in meters.
        groom_color: Optional ``(TotalPoints, 3)`` or ``(NumCurves, 3)`` float32 linear RGB.
        coord_preset: ``"ALEMBIC_YUP_CM"`` (default), ``"UE5_ZUP_CM"``, or ``"BLENDER_ZUP_M"``.
        export_groups: Optional iterable of integer group IDs to include (filters curves).
    Returns:
        Summary dict with curve/point counts, bytes written, groups included, and checksum.
    """
    pts_all = np.asarray(strands_points, dtype=np.float64).reshape(-1, 3)
    counts_all = np.asarray(curve_counts, dtype=np.int32).reshape(-1)
    n_curves = len(counts_all)
    if n_curves == 0:
        raise ValueError("write_ue5_groom_abc: no curves to export")
    if int(np.sum(counts_all)) != len(pts_all):
        raise ValueError(f"write_ue5_groom_abc: sum(curve_counts)={int(np.sum(counts_all))} != len(points)={len(pts_all)}")
    if np.any(counts_all < 2):
        raise ValueError("write_ue5_groom_abc: every curve must have at least 2 points")
    if not np.all(np.isfinite(pts_all)):
        raise ValueError("write_ue5_groom_abc: non-finite vertex positions")

    gid_all = np.zeros(n_curves, dtype=np.int32) if groom_group_id is None else np.asarray(groom_group_id, dtype=np.int32).reshape(n_curves)
    guide_all = np.ones(n_curves, dtype=np.int32) if groom_guide is None else np.asarray(groom_guide, dtype=np.int32).reshape(n_curves)
    ruv_all = np.full((n_curves, 2), 0.5, dtype=np.float32) if groom_root_uv is None else np.asarray(groom_root_uv, dtype=np.float32).reshape(n_curves, 2)
    w_all = np.full(len(pts_all), 0.002, dtype=np.float64) if groom_width is None else np.asarray(groom_width, dtype=np.float64).reshape(len(pts_all))

    if groom_color is None:
        col_all = np.full((len(pts_all), 3), [0.18, 0.11, 0.07], dtype=np.float32)
    else:
        c_arr = np.asarray(groom_color, dtype=np.float32)
        if c_arr.ndim == 2 and len(c_arr) == n_curves and c_arr.shape[1] >= 3:
            col_all = np.repeat(c_arr[:, :3], counts_all, axis=0)
        elif c_arr.ndim == 2 and len(c_arr) == len(pts_all) and c_arr.shape[1] >= 3:
            col_all = c_arr[:, :3].copy()
        else:
            raise ValueError("write_ue5_groom_abc: groom_color must be (NumCurves, 3) or (TotalPoints, 3)")
    col_all = np.clip(col_all, 0.0, 1.0).astype("<f4")

    # Optional per-zone group filtering.
    if export_groups is not None:
        allowed = {int(g) for g in export_groups}
        keep_c = np.isin(gid_all, list(allowed))
        if not np.any(keep_c):
            raise ValueError(f"write_ue5_groom_abc: no curves match export_groups={sorted(allowed)}")
        keep_p = np.repeat(keep_c, counts_all)
        pts_all = pts_all[keep_p]
        w_all = w_all[keep_p]
        col_all = col_all[keep_p]
        counts_all = counts_all[keep_c]
        gid_all = gid_all[keep_c]
        guide_all = guide_all[keep_c]
        ruv_all = ruv_all[keep_c]
        n_curves = len(counts_all)

    if cubic_bezier:
        preset_u = str(coord_preset or "ALEMBIC_YUP_CM").upper()
        sc_f = (float(ue5_scale) if preset_u == "BLENDER_ZUP_M" else 100.0 * float(ue5_scale))
        off_u = np.asarray(ue5_offset_cm, dtype=np.float64).reshape(3) * (0.01 if preset_u == "BLENDER_ZUP_M" else 1.0)
        pts_all, counts_all, w_all, col_all = tessellate_cubic_strands_5um(
            pts_all, counts_all, w_all, col_all,
            chord_error_m=5e-6 / max(float(ue5_scale), 1e-4),
            output_scale=sc_f, output_offset=off_u,
        )
        col_all = np.clip(col_all, 0.0, 1.0).astype("<f4")

    p_f32, w_f32 = _transform_points_and_widths(
        pts_all, w_all, coord_preset=coord_preset, ue5_scale=ue5_scale, ue5_offset_cm=ue5_offset_cm,
    )
    bmin = p_f32.min(axis=0).astype("<f8")
    bmax = p_f32.max(axis=0).astype("<f8")
    bnds_bytes = np.concatenate([bmin, bmax]).astype("<f8").tobytes()

    st = _OgawaStream()

    # 1. Build .arbGeomParams (exact UE5 Groom v1.5 contract).
    meta_int16_con = "arrayExtent=1;geoScope=con;isGeomParam=true;podExtent=1;podName=int16_t"
    meta_int32_uni = "arrayExtent=1;geoScope=uni;isGeomParam=true;podExtent=1;podName=int32_t"
    meta_v2f_uni = "arrayExtent=1;geoScope=uni;interpretation=vector;isGeomParam=true;podExtent=2;podName=float32_t"
    meta_f32_vtx = "arrayExtent=1;geoScope=vtx;isGeomParam=true;podExtent=1;podName=float32_t"
    meta_c3f_vtx = "arrayExtent=1;geoScope=vtx;interpretation=rgb;isGeomParam=true;podExtent=3;podName=float32_t"

    arb_children = [
        _write_array_prop(st, "groom_version_major", POD_INT16, 1, struct.pack("<h", 1), meta_int16_con),
        _write_array_prop(st, "groom_version_minor", POD_INT16, 1, struct.pack("<h", 5), meta_int16_con),
        _write_array_prop(st, "groom_group_id", POD_INT32, 1, gid_all.astype("<i4").tobytes(), meta_int32_uni),
        _write_array_prop(st, "groom_guide", POD_INT32, 1, guide_all.astype("<i4").tobytes(), meta_int32_uni),
        _write_array_prop(st, "groom_root_uv", POD_FLOAT32, 2, ruv_all.astype("<f4").tobytes(), meta_v2f_uni),
        _write_array_prop(st, "groom_width", POD_FLOAT32, 1, w_f32.tobytes(), meta_f32_vtx),
        _write_array_prop(st, "groom_color", POD_FLOAT32, 3, col_all.tobytes(), meta_c3f_vtx),
    ]
    arb_prop = _write_compound_prop(st, ".arbGeomParams", arb_children)

    # 2. Build .geom (AbcGeom_Curve_v2).
    # curveBasisAndType = [kLinear=1, kNonPeriodic=0, kNoBasis=0, 0]
    geom_meta = "schema=AbcGeom_Curve_v2;schemaBaseType=AbcGeom_GeomBase_v1"
    geom_children = [
        _write_scalar_prop(st, ".selfBnds", POD_FLOAT64, 6, bnds_bytes, "interpretation=box"),
        _write_array_prop(st, "P", POD_FLOAT32, 3, p_f32.tobytes(), "geoScope=vtx;interpretation=point", is_homogenous=False),
        _write_array_prop(st, "nVertices", POD_INT32, 1, counts_all.astype("<i4").tobytes(), ""),
        _write_scalar_prop(st, "curveBasisAndType", POD_UINT8, 4, bytes((1, 0, 0, 0)), ""),
        _write_array_prop(st, "width", POD_FLOAT32, 1, w_f32.tobytes(), meta_f32_vtx),
        arb_prop,
    ]
    geom_prop = _write_compound_prop(st, ".geom", geom_children, geom_meta)

    # Curve shape IObject (leaf, no children). Sanitize '/' & NUL so Alembic hierarchy paths stay valid.
    safe_name = str(groom_name or "Angelo_Groom").replace("/", "_").replace("\\", "_").replace("\x00", "").strip()[:48] or "Angelo_Groom"
    shape_name = f"{safe_name}Shape"
    shape_props_ref = st.write_group([geom_prop[0], st.write_data(geom_prop[1])])
    shape_hashes_ref = st.write_data(_hash16(p_f32.tobytes()) + b"\x00" * 16)
    shape_obj_ref = st.write_group([shape_props_ref, shape_hashes_ref])
    shape_meta_idx = st.meta_index(
        "schema=AbcGeom_Curve_v2;schemaBaseType=AbcGeom_GeomBase_v1;schemaObjTitle=AbcGeom_Curve_v2:.geom"
    )
    sb = shape_name.encode("utf-8")
    shape_child_hdr = struct.pack("<I", len(sb)) + sb + bytes((shape_meta_idx,)) + _hash32(sb, p_f32.tobytes()[:64])

    # 3. Build parent Xform IObject (identity 4x4 matrix).
    xform_name = safe_name
    ident = np.eye(4, dtype="<f8").tobytes()
    xform_children = [
        _write_scalar_prop(st, ".inherits", POD_BOOL, 1, b"\x01", ""),
        _write_scalar_prop(st, ".ops", POD_UINT8, 1, bytes((0x30,)), ""),  # kMatrixOperation
        _write_scalar_prop(st, ".vals", POD_FLOAT64, 16, ident, ""),
    ]
    xform_prop = _write_compound_prop(st, ".xform", xform_children, "schema=AbcGeom_Xform_v3")
    vis_prop = _write_scalar_prop(st, "visible", POD_INT8, 1, b"\x01", "")
    xform_props_ref = st.write_group([
        xform_prop[0], vis_prop[0], st.write_data(xform_prop[1] + vis_prop[1]),
    ])
    xform_obj_ref = st.write_group([xform_props_ref, shape_obj_ref, st.write_data(shape_child_hdr)])
    xform_meta_idx = st.meta_index(
        "schema=AbcGeom_Xform_v3;schemaObjTitle=AbcGeom_Xform_v3:.xform"
    )
    xb = xform_name.encode("utf-8")
    xform_child_hdr = struct.pack("<I", len(xb)) + xb + bytes((xform_meta_idx,)) + _hash32(xb, bnds_bytes)

    # 4. Build Top IObject (holds .childBnds, UE5 Groom v1.5 top-level version tags, and xform child).
    child_bnds_prop = _write_scalar_prop(st, ".childBnds", POD_FLOAT64, 6, bnds_bytes, "interpretation=box")
    top_vmaj = _write_array_prop(st, "groom_version_major", POD_INT16, 1, struct.pack("<h", 1), meta_int16_con)
    top_vmin = _write_array_prop(st, "groom_version_minor", POD_INT16, 1, struct.pack("<h", 5), meta_int16_con)
    top_props_ref = st.write_group([
        child_bnds_prop[0], top_vmaj[0], top_vmin[0],
        st.write_data(child_bnds_prop[1] + top_vmaj[1] + top_vmin[1]),
    ])
    top_obj_ref = st.write_group([top_props_ref, xform_obj_ref, st.write_data(xform_child_hdr)])

    # 5. Archive metadata, default uniform time sampling (1.0s @ t=0.0), and indexed metadata table.
    now_str = datetime.now(timezone.utc).strftime("%a %b %d %H:%M:%S %Y")
    top_meta = (
        "FramesPerTimeUnit=24.000000;"
        "_ai_AlembicVersion=Alembic 1.8.3 (Angelo Ogawa UE5 Groom v1.5);"
        "_ai_Application=Angelo;"
        f"_ai_DateWritten={now_str};"
        "_ai_Description=UE5 Groom v1.5 Hair Strands"
    ).encode("utf-8")
    # TimeSampling[0]: maxSample=1 (u32), timePerCycle=1.0 (f64), numSamples=1 (u32), sample0=0.0 (f64).
    ts_blob = struct.pack("<IdId", 1, 1.0, 1, 0.0)

    root_ref = st.write_group([
        st.write_data(struct.pack("<I", ABC_ARCHIVE_VERSION)),
        st.write_data(struct.pack("<I", ABC_FILE_VERSION)),
        top_obj_ref,
        st.write_data(top_meta),
        st.write_data(ts_blob),
        st.write_data(st.encode_metadata_table()),
    ])
    blob = st.finalize(root_ref)

    parent_dir = os.path.dirname(os.path.abspath(filepath))
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".angelo_abc_", suffix=".abc", dir=parent_dir or None)
    verified_info = None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        if verify:
            verified_info = inspect_ogawa_groom(tmp_path)
            if (verified_info["curves"] != int(n_curves)
                    or verified_info["points"] != int(len(p_f32))
                    or not verified_info["counts_sum_matches"]
                    or verified_info["groom_version"] != (1, 5)):
                raise ValueError(
                    f"UE5 Groom .abc pre-publish verification failed: {verified_info['curves']}/{n_curves} curves, "
                    f"{verified_info['points']}/{len(p_f32)} points, ver={verified_info['groom_version']}"
                )
        from . import shared_replace
        shared_replace.replace(tmp_path, filepath)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    res = {
        "filepath": os.path.abspath(filepath),
        "bytes": len(blob),
        "curves": int(n_curves),
        "points": int(len(p_f32)),
        "groups": sorted(int(g) for g in np.unique(gid_all).tolist()),
        "coord_preset": str(coord_preset).upper(),
        "sha256": hashlib.sha256(blob).hexdigest(),
    }
    if verified_info is not None:
        res["verified"] = verified_info
    return res
