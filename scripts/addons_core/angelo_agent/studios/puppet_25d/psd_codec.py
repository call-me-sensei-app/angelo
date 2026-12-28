# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Adobe Photoshop (.psd v1) layered RGBA reader & writer (zero external deps, cross-platform).

Supports 8-bit RGB/RGBA PSD Version 1 with uncompressed (0) and PackBits RLE (1) channel compression,
full Unicode layer names via Adobe ``8BIMluni`` UTF-16BE blocks (CJK/Japanese/Korean/Latin), layer masks
(``ch_id == -2``), opacity, visibility, cumulative pixel DoS cap, and merged composite preview.
"""

from __future__ import annotations

import os
from pathlib import Path
import struct
import tempfile

import numpy as np

from .psd_binary import (
    MAX_PSD_DIM,
    MAX_PSD_FILE_BYTES,
    MAX_PSD_LAYERS,
    MAX_TOTAL_PSD_PIXELS,
    _alpha_composite_layers,
    _atomic_replace,
    _decode_plane,
    _encode_rle_plane,
    _luni_block,
    _parse_luni_name,
    _pascal_name_padded4,
    _unpack,
    packbits_decode,  # noqa: F401
    packbits_encode,
)


def write_psd(
    path: str | Path,
    canvas_w: int,
    canvas_h: int,
    layers: list[dict],
    *,
    overwrite: bool = False,
) -> dict:
    """Write a valid Adobe Photoshop v1 8-bit RGBA ``.psd`` file atomically (Unicode names, no symlinks)."""
    out_p = Path(path)
    if out_p.is_symlink():
        raise ValueError(f"Refusing to write PSD through symlink: {out_p}")
    if out_p.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite existing PSD without overwrite=True: {out_p}")
    w, h = int(canvas_w), int(canvas_h)
    if w <= 0 or h <= 0 or w > MAX_PSD_DIM or h > MAX_PSD_DIM:
        raise ValueError(f"PSD canvas {w}x{h} outside allowed range (1..{MAX_PSD_DIM})")
    if not layers or len(layers) > MAX_PSD_LAYERS:
        raise ValueError(f"PSD requires 1..{MAX_PSD_LAYERS} layers (got {len(layers)})")

    norm_layers = []
    for idx, item in enumerate(layers):
        arr = np.ascontiguousarray(item["rgba_u8"], dtype=np.uint8)
        if arr.ndim != 3 or arr.shape[2] != 4:
            raise ValueError(f"Layer {idx} rgba_u8 must be (H, W, 4), got {arr.shape}")
        if "bbox" in item and item["bbox"] is not None:
            top, left, bottom, right = [int(v) for v in item["bbox"]]
        elif arr.shape[0] == h and arr.shape[1] == w:
            ys, xs = np.nonzero(arr[..., 3] > 0)
            if len(ys):
                top, bottom = int(ys.min()), int(ys.max()) + 1
                left, right = int(xs.min()), int(xs.max()) + 1
                arr = np.ascontiguousarray(arr[top:bottom, left:right], dtype=np.uint8)
            else:
                top, left, bottom, right = 0, 0, 0, 0
                arr = np.zeros((0, 0, 4), dtype=np.uint8)
        else:
            top, left, bottom, right = 0, 0, int(arr.shape[0]), int(arr.shape[1])
        if (bottom - top) != arr.shape[0] or (right - left) != arr.shape[1]:
            raise ValueError(f"Layer {idx} bbox {(top, left, bottom, right)} mismatches shape {arr.shape[:2]}")
        norm_layers.append({
            "name": str(item.get("name") or f"Layer_{idx}"),
            "bbox": (top, left, bottom, right),
            "opacity": float(np.clip(item.get("opacity", 1.0), 0.0, 1.0)),
            "visible": bool(item.get("visible", True)),
            "rgba_u8": arr,
        })

    header = struct.pack(">4sH6sHIIHH", b"8BPS", 1, b"\x00" * 6, 4, h, w, 8, 3)
    color_mode = struct.pack(">I", 0)
    img_resources = struct.pack(">I", 0)

    layer_records = bytearray()
    channel_blobs = bytearray()
    for lyr in norm_layers:
        top, left, bottom, right = lyr["bbox"]
        arr = lyr["rgba_u8"]
        ch_specs = ((-1, 3), (0, 0), (1, 1), (2, 2))
        ch_info = bytearray()
        for ch_id, ch_idx in ch_specs:
            if arr.shape[0] == 0 or arr.shape[1] == 0:
                payload = struct.pack(">H", 0)
            else:
                payload = struct.pack(">H", 1) + _encode_rle_plane(arr[..., ch_idx])
            ch_info.extend(struct.pack(">hI", ch_id, len(payload)))
            channel_blobs.extend(payload)

        opacity_byte = int(np.clip(round(lyr["opacity"] * 255.0), 0, 255))
        flags = 0x00 if lyr["visible"] else 0x02
        extra = struct.pack(">II", 0, 0) + _pascal_name_padded4(lyr["name"]) + _luni_block(lyr["name"])
        layer_records.extend(struct.pack(">iiiiH", top, left, bottom, right, 4))
        layer_records.extend(ch_info)
        layer_records.extend(struct.pack(">4s4sBBBB", b"8BIM", b"norm", opacity_byte, 0, flags, 0))
        layer_records.extend(struct.pack(">I", len(extra)))
        layer_records.extend(extra)

    # Negative layer count signals first merged alpha channel is transparency (Photoshop PSD spec).
    layer_info_body = struct.pack(">h", -len(norm_layers)) + bytes(layer_records) + bytes(channel_blobs)
    if len(layer_info_body) % 2 == 1:
        layer_info_body += b"\x00"
    layer_info = struct.pack(">I", len(layer_info_body)) + layer_info_body
    global_mask = struct.pack(">I", 0)
    layer_mask_section = struct.pack(">I", len(layer_info) + len(global_mask)) + layer_info + global_mask

    merged = _alpha_composite_layers(w, h, norm_layers)
    row_counts = bytearray()
    row_payloads = []
    for ch_idx in (0, 1, 2, 3):
        plane = merged[..., ch_idx]
        for y in range(h):
            enc = packbits_encode(plane[y].tobytes())
            row_counts.extend(struct.pack(">H", len(enc)))
            row_payloads.append(enc)
    image_data = struct.pack(">H", 1) + bytes(row_counts) + b"".join(row_payloads)

    blob = header + color_mode + img_resources + layer_mask_section + image_data
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_psd_", suffix=".psd", dir=str(out_p.parent))
    tmp_p = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(blob)
        _atomic_replace(tmp_p, out_p)
    except Exception:
        if tmp_p.exists():
            tmp_p.unlink(missing_ok=True)
        raise

    return {
        "path": str(out_p),
        "width": w,
        "height": h,
        "layer_count": len(norm_layers),
        "layer_names": [l["name"] for l in norm_layers],
        "bytes": len(blob),
    }


def read_psd(path: str | Path) -> dict:
    """Safely parse an 8-bit RGB/RGBA Adobe PSD v1 file into full-canvas RGBA layers (bottom-to-top)."""
    p = Path(path)
    if not p.is_file() or p.is_symlink():
        raise ValueError(f"PSD path must be a regular non-symlink file: {p}")
    size = p.stat().st_size
    if size < 26 or size > MAX_PSD_FILE_BYTES:
        raise ValueError(f"PSD file size {size} B outside allowed range (26..{MAX_PSD_FILE_BYTES} B)")
    buf = p.read_bytes()
    n_buf = len(buf)

    sig, version, _res, channels, h, w, depth, color_mode = _unpack(">4sH6sHIIHH", buf, 0, n_buf, "header")
    if sig != b"8BPS" or version != 1:
        raise ValueError(f"Unsupported PSD signature/version: {sig!r} v{version}")
    if depth != 8 or color_mode != 3:
        raise ValueError(f"Only 8-bit RGB/RGBA PSDs are supported (got depth={depth}, mode={color_mode})")
    if w <= 0 or h <= 0 or w > MAX_PSD_DIM or h > MAX_PSD_DIM:
        raise ValueError(f"PSD dimensions {w}x{h} exceed safety cap ({MAX_PSD_DIM})")
    if channels < 3 or channels > 16:
        raise ValueError(f"Unsupported PSD channel count: {channels}")

    pos = 26
    cm_len = _unpack(">I", buf, pos, n_buf, "color_mode_len")[0]
    pos += 4 + cm_len
    if pos > n_buf:
        raise ValueError("Truncated PSD Color Mode section")
    ir_len = _unpack(">I", buf, pos, n_buf, "image_resources_len")[0]
    pos += 4 + ir_len
    if pos + 4 > n_buf:
        raise ValueError("Truncated PSD before Layer and Mask section")

    lm_len = _unpack(">I", buf, pos, n_buf, "layer_mask_len")[0]
    pos += 4
    lm_end = pos + lm_len
    if lm_end > n_buf:
        raise ValueError("Truncated PSD Layer and Mask section")

    parsed_layers = []
    warnings: list[str] = []
    raw_count = 0
    total_pixels = 0

    if lm_len >= 6:
        li_len = _unpack(">I", buf, pos, lm_end, "layer_info_len")[0]
        pos += 4
        if li_len >= 2 and pos + li_len <= lm_end:
            raw_count = _unpack(">h", buf, pos, lm_end, "layer_count")[0]
            pos += 2
            layer_count = abs(raw_count)
            if layer_count > MAX_PSD_LAYERS:
                raise ValueError(f"PSD has {layer_count} layers (cap {MAX_PSD_LAYERS})")
            if layer_count * w * h > MAX_TOTAL_PSD_PIXELS:
                raise ValueError(
                    f"PSD decoded canvas pixel budget exceeded ({layer_count}x{w}x{h} > {MAX_TOTAL_PSD_PIXELS} px)"
                )
            metas = []
            for idx in range(layer_count):
                top, left, bottom, right, n_ch = _unpack(">iiiiH", buf, pos, lm_end, f"layer[{idx}]")
                pos += 18
                if n_ch > 32:
                    raise ValueError(f"PSD layer {idx} has excessive channel count ({n_ch})")
                ch_list = []
                for _ in range(n_ch):
                    ch_id, ch_len = _unpack(">hI", buf, pos, lm_end, f"layer[{idx}].channel")
                    pos += 6
                    ch_list.append((ch_id, ch_len))
                blend_sig, blend_key, opacity, clipping, flags, _pad = _unpack(
                    ">4s4sBBBB", buf, pos, lm_end, f"layer[{idx}].blend"
                )
                if blend_sig != b"8BIM":
                    raise ValueError(f"Invalid PSD layer blend signature: {blend_sig!r}")
                pos += 12
                extra_len = _unpack(">I", buf, pos, lm_end, f"layer[{idx}].extra_len")[0]
                pos += 4
                extra_end = pos + extra_len
                if extra_end > lm_end:
                    raise ValueError("Truncated PSD layer extra data")

                mask_meta = None
                m_len = _unpack(">I", buf, pos, extra_end, f"layer[{idx}].mask_len")[0]
                pos += 4
                if pos + m_len > extra_end:
                    raise ValueError("Truncated PSD layer mask data")
                if m_len >= 20:
                    mt, ml, mb, mr, m_def, m_flags = _unpack(">iiiiBB", buf, pos, pos + m_len, f"layer[{idx}].mask")
                    mask_meta = {"bbox": (mt, ml, mb, mr), "default": m_def, "disabled": bool(m_flags & 0x02)}
                pos += m_len

                br_len = _unpack(">I", buf, pos, extra_end, f"layer[{idx}].blend_ranges_len")[0]
                pos += 4 + br_len
                if pos > extra_end:
                    raise ValueError("Truncated PSD layer blending ranges")

                name_len = buf[pos] if pos < extra_end else 0
                raw_name = buf[pos + 1:min(extra_end, pos + 1 + name_len)]
                legacy_name = raw_name.decode("cp1252", errors="replace").strip()
                pascal_padded = ((1 + name_len) + 3) & ~3
                luni_name = _parse_luni_name(buf, min(extra_end, pos + pascal_padded), extra_end)
                name = luni_name or legacy_name or f"Layer_{idx}"
                pos = extra_end
                if blend_key != b"norm":
                    warnings.append(f"Layer {name!r} blend mode {blend_key.decode('ascii', 'replace')!r} rasterized as normal")
                if clipping:
                    warnings.append(f"Layer {name!r} PSD clipping flag noted (verify clip_to mapping)")
                metas.append({
                    "name": name, "bbox": (top, left, bottom, right),
                    "opacity": float(opacity) / 255.0, "visible": not bool(flags & 0x02),
                    "channels": ch_list, "mask_meta": mask_meta,
                })

            for meta in metas:
                top, left, bottom, right = meta["bbox"]
                lh, lw = max(0, bottom - top), max(0, right - left)
                if lh > MAX_PSD_DIM or lw > MAX_PSD_DIM:
                    raise ValueError(f"Layer {meta['name']!r} size {lw}x{lh} exceeds safety cap")
                total_pixels += w * h
                if total_pixels > MAX_TOTAL_PSD_PIXELS:
                    raise ValueError(f"PSD total pixel budget exceeded ({total_pixels} > {MAX_TOTAL_PSD_PIXELS})")

                planes = {}
                mask_plane = None
                for ch_id, ch_len in meta["channels"]:
                    ch_end = pos + ch_len
                    if ch_end > lm_end or ch_len < 2:
                        raise ValueError(f"Truncated channel {ch_id} in layer {meta['name']!r}")
                    comp = _unpack(">H", buf, pos, ch_end, f"channel[{ch_id}].comp")[0]
                    if ch_id in (-1, 0, 1, 2):
                        plane, _ = _decode_plane(buf, pos + 2, lh, lw, comp, limit=ch_end)
                        planes[ch_id] = plane
                    elif ch_id == -2 and meta["mask_meta"] and not meta["mask_meta"]["disabled"]:
                        mt, ml, mb, mr = meta["mask_meta"]["bbox"]
                        mh, mw = max(0, mb - mt), max(0, mr - ml)
                        if mh <= MAX_PSD_DIM and mw <= MAX_PSD_DIM:
                            mask_plane, _ = _decode_plane(buf, pos + 2, mh, mw, comp, limit=ch_end)
                    pos = ch_end

                canvas = np.zeros((h, w, 4), dtype=np.uint8)
                if lh > 0 and lw > 0:
                    patch = np.zeros((lh, lw, 4), dtype=np.uint8)
                    patch[..., 0] = planes.get(0, np.zeros((lh, lw), dtype=np.uint8))
                    patch[..., 1] = planes.get(1, np.zeros((lh, lw), dtype=np.uint8))
                    patch[..., 2] = planes.get(2, np.zeros((lh, lw), dtype=np.uint8))
                    patch[..., 3] = planes.get(-1, np.full((lh, lw), 255, dtype=np.uint8))
                    y0, y1 = max(0, top), min(h, bottom)
                    x0, x1 = max(0, left), min(w, right)
                    if y1 > y0 and x1 > x0:
                        canvas[y0:y1, x0:x1] = patch[y0 - top:y1 - top, x0 - left:x1 - left]

                if mask_plane is not None and meta["mask_meta"]:
                    mm = meta["mask_meta"]
                    mt, ml, mb, mr = mm["bbox"]
                    full_mask = np.full((h, w), int(mm["default"]), dtype=np.uint8)
                    my0, my1 = max(0, mt), min(h, mb)
                    mx0, mx1 = max(0, ml), min(w, mr)
                    if my1 > my0 and mx1 > mx0:
                        full_mask[my0:my1, mx0:mx1] = mask_plane[my0 - mt:my1 - mt, mx0 - ml:mx1 - ml]
                    canvas[..., 3] = ((canvas[..., 3].astype(np.uint16) * full_mask.astype(np.uint16) + 127) // 255).astype(np.uint8)

                parsed_layers.append({
                    "name": meta["name"], "bbox": (top, left, bottom, right),
                    "opacity": meta["opacity"], "visible": meta["visible"], "rgba_u8": canvas,
                })

    if not parsed_layers and lm_end + 2 <= n_buf:
        comp = _unpack(">H", buf, lm_end, n_buf, "merged.comp")[0]
        p_cur = lm_end + 2
        use_alpha_ch = (channels >= 4) and (raw_count < 0)
        keep_ch = 4 if use_alpha_ch else 3
        planes = []
        if comp == 0:
            for ci in range(min(channels, keep_ch)):
                pl, p_cur = _decode_plane(buf, p_cur, h, w, 0, limit=n_buf)
                planes.append(pl)
        elif comp == 1:
            table_bytes = 2 * h * channels
            if p_cur + table_bytes > n_buf:
                raise ValueError("Truncated flattened PSD PackBits table")
            all_lens = struct.unpack(f">{h * channels}H", buf[p_cur:p_cur + table_bytes])
            p_cur += table_bytes
            for ci in range(channels):
                out = np.empty((h, w), dtype=np.uint8)
                for y in range(h):
                    rlen = all_lens[ci * h + y]
                    if p_cur + rlen > n_buf:
                        raise ValueError("Truncated flattened PSD PackBits row")
                    out[y] = np.frombuffer(packbits_decode(buf[p_cur:p_cur + rlen], w), dtype=np.uint8)
                    p_cur += rlen
                if ci < keep_ch:
                    planes.append(out)
        else:
            raise ValueError(f"Unsupported flattened PSD compression {comp}")
        canvas = np.full((h, w, 4), 255, dtype=np.uint8)
        for ci, pl in enumerate(planes[:keep_ch]):
            canvas[..., ci] = pl
        parsed_layers.append({
            "name": "Background", "bbox": (0, 0, h, w),
            "opacity": 1.0, "visible": True, "rgba_u8": canvas,
        })

    return {"width": w, "height": h, "layers": parsed_layers, "warnings": warnings}
