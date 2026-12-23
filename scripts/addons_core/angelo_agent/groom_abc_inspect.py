# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent read-only Ogawa v1 Alembic parser & UE5 Groom v1.5 verifier (zero bpy)."""

import struct

import numpy as np

OGAWA_MAGIC = b"Ogawa"

POD_NAMES = {
    0: "bool_t", 1: "uint8_t", 2: "int8_t", 3: "uint16_t", 4: "int16_t",
    5: "uint32_t", 6: "int32_t", 7: "uint64_t", 8: "int64_t",
    9: "float16_t", 10: "float32_t", 11: "float64_t", 12: "string",
}


def _read_group(data, off):
    if off == 0:
        return []
    cnt = struct.unpack_from("<Q", data, off)[0]
    out = []
    for i in range(cnt):
        val = struct.unpack_from("<Q", data, off + 8 + i * 8)[0]
        is_data = bool(val & (1 << 63))
        pos = val & ~(1 << 63)
        if is_data:
            if pos == 0:
                out.append(("DATA", b""))
            else:
                sz = struct.unpack_from("<Q", data, pos)[0]
                out.append(("DATA", data[pos + 8:pos + 8 + sz]))
        else:
            out.append(("GROUP", pos))
    return out


def _parse_metas(meta_bytes):
    metas = [""]
    pos = 0
    while pos < len(meta_bytes):
        ln = meta_bytes[pos]
        pos += 1
        metas.append(meta_bytes[pos:pos + ln].decode("utf-8", errors="replace"))
        pos += ln
    return metas


def _parse_prop_headers(buf, metas):
    pos = 0
    props = []
    while pos < len(buf):
        info = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        ptype = info & 0x3
        size_hint = (info >> 2) & 0x3
        pod = (info >> 4) & 0xF
        has_ts = bool(info & (1 << 8))
        has_fl = bool(info & (1 << 9))
        extent = (info >> 12) & 0xFF
        meta_idx = (info >> 20) & 0xFF
        fmt, step = {0: ("<B", 1), 1: ("<H", 2), 2: ("<I", 4)}[size_hint]
        n_samp = 0
        if ptype != 0:
            n_samp = struct.unpack_from(fmt, buf, pos)[0]
            pos += step
        if has_fl:
            pos += 2 * step
        if has_ts:
            pos += step
        nlen = struct.unpack_from(fmt, buf, pos)[0]
        pos += step
        name = buf[pos:pos + nlen].decode("utf-8", errors="replace")
        pos += nlen
        if meta_idx == 0xFF:
            mlen = struct.unpack_from(fmt, buf, pos)[0]
            pos += step
            meta = buf[pos:pos + mlen].decode("utf-8", errors="replace")
            pos += mlen
        else:
            meta = metas[meta_idx] if meta_idx < len(metas) else ""
        props.append({
            "name": name, "ptype": ptype, "pod": pod, "pod_name": POD_NAMES.get(pod, str(pod)),
            "extent": extent, "n_samples": n_samp, "meta": meta,
        })
    return props


def _extract_compound(data, grp_off, metas):
    items = _read_group(data, grp_off)
    if not items or items[-1][0] != "DATA":
        return {}
    hdrs = _parse_prop_headers(items[-1][1], metas)
    out = {}
    for idx, h in enumerate(hdrs):
        if idx >= len(items) - 1 or items[idx][0] != "GROUP":
            continue
        sub_off = items[idx][1]
        if h["ptype"] == 0:
            out[h["name"]] = {"header": h, "children": _extract_compound(data, sub_off, metas)}
        else:
            sub = _read_group(data, sub_off)
            raw = sub[0][1][16:] if (sub and sub[0][0] == "DATA" and len(sub[0][1]) >= 16) else b""
            out[h["name"]] = {"header": h, "raw": raw}
    return out


def inspect_ogawa_groom(filepath):
    """Independently read and verify an Ogawa Alembic UE5 Groom v1.5 archive (zero bpy)."""
    with open(filepath, "rb") as f:
        data = f.read()
    if len(data) < 16 or data[:5] != OGAWA_MAGIC:
        raise ValueError("Not a valid Ogawa Alembic file")
    root_off = struct.unpack_from("<Q", data, 8)[0]
    root = _read_group(data, root_off)
    if len(root) < 6:
        raise ValueError("Truncated Ogawa Alembic root group")
    metas = _parse_metas(root[5][1])
    top_items = _read_group(data, root[2][1])
    top_props = _extract_compound(data, top_items[0][1], metas) if top_items and top_items[0][0] == "GROUP" else {}
    top_ver = None
    if "groom_version_major" in top_props and "groom_version_minor" in top_props:
        top_ver = (
            int(np.frombuffer(top_props["groom_version_major"]["raw"], dtype="<i2")[0]),
            int(np.frombuffer(top_props["groom_version_minor"]["raw"], dtype="<i2")[0]),
        )
    xform_items = _read_group(data, top_items[1][1])
    shape_items = _read_group(data, xform_items[1][1])
    shape_props = _extract_compound(data, shape_items[0][1], metas)
    geom = shape_props[".geom"]["children"]
    arb = geom[".arbGeomParams"]["children"]

    counts = np.frombuffer(geom["nVertices"]["raw"], dtype="<i4")
    positions = np.frombuffer(geom["P"]["raw"], dtype="<f4").reshape(-1, 3)
    ver_maj = int(np.frombuffer(arb["groom_version_major"]["raw"], dtype="<i2")[0])
    ver_min = int(np.frombuffer(arb["groom_version_minor"]["raw"], dtype="<i2")[0])
    group_ids = np.frombuffer(arb["groom_group_id"]["raw"], dtype="<i4")
    guides = np.frombuffer(arb["groom_guide"]["raw"], dtype="<i4")
    root_uvs = np.frombuffer(arb["groom_root_uv"]["raw"], dtype="<f4").reshape(-1, 2)
    widths = np.frombuffer(arb["groom_width"]["raw"], dtype="<f4")
    colors = np.frombuffer(arb["groom_color"]["raw"], dtype="<f4").reshape(-1, 3)

    return {
        "ogawa_version": struct.unpack_from(">H", data, 6)[0],
        "file_version": struct.unpack_from("<I", root[1][1], 0)[0],
        "groom_version": (ver_maj, ver_min),
        "top_groom_version": top_ver,
        "curves": int(len(counts)),
        "points": int(len(positions)),
        "counts_sum_matches": bool(int(counts.sum()) == len(positions)),
        "arb_headers": {k: v["header"] for k, v in arb.items()},
        "groups": sorted(int(g) for g in np.unique(group_ids).tolist()),
        "guides_count": int(np.count_nonzero(guides)),
        "root_uv_shape": list(root_uvs.shape),
        "width_shape": list(widths.shape),
        "color_shape": list(colors.shape),
        "positions_finite": bool(np.all(np.isfinite(positions))),
        "bounds_min": [round(float(x), 4) for x in positions.min(axis=0)],
        "bounds_max": [round(float(x), 4) for x in positions.max(axis=0)],
    }
