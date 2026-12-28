# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python/NumPy LiDAR parsers (.LAS 1.2-1.4, .E57 page framing, .XYZ/.PTS) & float64 georeferencing."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path
import struct
import xml.etree.ElementTree as ET

import numpy as np

_E57_PAGE_SIZE = 1024
_E57_PAYLOAD_SIZE = 1020


def _srgb_to_linear_np(c):
    a = np.clip(np.asarray(c, dtype=np.float32), 0.0, 1.0)
    return np.where(a <= 0.04045, a / 12.92, np.power((a + 0.055) / 1.055, 2.4)).astype(np.float32)


def has_laz_backend() -> str | None:
    """Detect optional LAZ decoder safely (requires laspy + an active LAZ backend such as lazrs/laszip)."""
    if importlib.util.find_spec("laspy") is None:
        return None
    try:
        import laspy  # type: ignore

        avail = laspy.LazBackend.detect_available() if hasattr(laspy, "LazBackend") else ()
        if avail:
            return f"laspy:{avail[0].name.lower()}"
        return None
    except Exception:
        return None


def inspect_las_header(filepath: str | Path) -> dict:
    """Safely parse LAS 1.2-1.4 public header with bounds validation (zero point allocation)."""
    p = Path(filepath)
    fsize = p.stat().st_size
    if fsize < 227:
        raise ValueError("File smaller than minimum 227-byte LAS header.")
    with p.open("rb") as f:
        hdr = f.read(min(375, fsize))
    if hdr[:4] != b"LASF":
        raise ValueError("Invalid LAS signature (expected 'LASF').")
    ver_maj, ver_min = struct.unpack_from("<BB", hdr, 24)
    header_size = struct.unpack_from("<H", hdr, 94)[0]
    offset_to_data = struct.unpack_from("<I", hdr, 96)[0]
    raw_fmt = hdr[104]
    # LASzip sets bit 7 (0x80) and/or bit 6 (0x40) on point_data_format_id
    is_laz = bool(raw_fmt & 0xC0)
    point_fmt = int(raw_fmt & 0x3F)
    rec_len = struct.unpack_from("<H", hdr, 105)[0]
    legacy_cnt = struct.unpack_from("<I", hdr, 107)[0]
    sx, sy, sz = struct.unpack_from("<ddd", hdr, 131)
    ox, oy, oz = struct.unpack_from("<ddd", hdr, 155)
    max_x, min_x, max_y, min_y, max_z, min_z = struct.unpack_from("<dddddd", hdr, 179)

    point_count = legacy_cnt
    if (ver_maj > 1 or ver_min >= 4) and len(hdr) >= 255:
        ext_cnt = struct.unpack_from("<Q", hdr, 247)[0]
        if ext_cnt > 0 or legacy_cnt == 0:
            point_count = ext_cnt

    if offset_to_data < max(227, header_size):
        raise ValueError(f"Invalid LAS offset_to_data {offset_to_data} (< header_size {header_size}).")
    if point_fmt > 10:
        raise ValueError(f"Unsupported LAS point data record format {point_fmt}.")
    if rec_len < 12:
        raise ValueError(f"Invalid LAS point record length {rec_len} (< 12 bytes).")
    if not is_laz and offset_to_data + point_count * rec_len > fsize:
        raise ValueError(
            f"Untrusted LAS header: declared {point_count} * {rec_len} bytes at offset {offset_to_data} exceeds file size {fsize}."
        )
    return {
        "format": "LAZ" if is_laz else "LAS",
        "version": f"{ver_maj}.{ver_min}",
        "point_format": point_fmt,
        "record_length": int(rec_len),
        "offset_to_data": int(offset_to_data),
        "point_count": int(point_count),
        "scale": [sx, sy, sz],
        "offset": [ox, oy, oz],
        "bounds_min": [min_x, min_y, min_z],
        "bounds_max": [max_x, max_y, max_z],
        "is_laz": is_laz,
        "file_bytes": fsize,
    }


def read_e57_logical_slice(filepath: str | Path, physical_offset: int, length: int, *, page_size: int = _E57_PAGE_SIZE) -> bytes:
    """Strip 4-byte CRC-32C trailers from ASTM E57 physical pages (using header's page_size) to read exact logical bytes."""
    p = Path(filepath)
    pg_sz = max(64, int(page_size))
    pay_sz = pg_sz - 4
    out = bytearray()
    phys = int(physical_offset)
    rem = int(length)
    with p.open("rb") as f:
        while rem > 0:
            page_idx, page_off = divmod(phys, pg_sz)
            if page_off >= pay_sz:
                page_idx += 1
                page_off = 0
                phys = page_idx * pg_sz
            avail = pay_sz - page_off
            take = min(rem, avail)
            f.seek(phys)
            chunk = f.read(take)
            if not chunk:
                break
            out.extend(chunk)
            rem -= len(chunk)
            phys += len(chunk)
            if page_off + len(chunk) >= pay_sz:
                phys += 4  # skip 4-byte CRC-32C page trailer
    return bytes(out)


def inspect_e57_header(filepath: str | Path) -> dict:
    """Parse ASTM E57 48-byte binary header + XML metadata catalog cleanly (rejecting DOCTYPE/ENTITY XML attacks)."""
    p = Path(filepath)
    fsize = p.stat().st_size
    if fsize < 48:
        raise ValueError("File smaller than 48-byte ASTM E57 header.")
    with p.open("rb") as f:
        hdr = f.read(48)
    if hdr[:8] != b"ASTM-E57":
        raise ValueError("Invalid E57 signature (expected 'ASTM-E57').")
    ver_maj, ver_min, file_phys_len, xml_phys_off, xml_log_len, page_size = struct.unpack_from("<IIQQQQ", hdr, 8)
    if page_size < 64 or page_size > 65536:
        raise ValueError(f"Untrusted E57 page_size {page_size}.")
    if xml_log_len > 64 * 1024 * 1024 or xml_phys_off >= fsize:
        raise ValueError("Untrusted E57 XML offset/length exceeds safety limits.")
    xml_bytes = read_e57_logical_slice(p, xml_phys_off, xml_log_len, page_size=int(page_size))
    xml_text = xml_bytes.decode("utf-8", errors="replace").strip("\x00 ")
    if "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
        raise ValueError("Refusing E57 XML containing DOCTYPE or ENTITY declarations.")
    scan_count = 0
    point_count = 0
    try:
        root = ET.fromstring(xml_text)
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if tag == "points" and el.attrib.get("recordCount"):
                scan_count += 1
                point_count += int(el.attrib["recordCount"])
    except ET.ParseError:
        pass
    return {
        "format": "E57",
        "version": f"{ver_maj}.{ver_min}",
        "page_size": int(page_size),
        "file_physical_length": int(file_phys_len),
        "xml_bytes": int(xml_log_len),
        "scan_count": scan_count,
        "point_count": point_count,
        "import_supported": False,
        "file_bytes": fsize,
    }


def _split_ascii_line(line: str):
    s = line.strip()
    if not s or s.startswith("#") or s.startswith("//"):
        return ()
    if "," in s:
        return [tok for tok in s.replace(";", ",").split(",") if tok.strip()]
    if ";" in s:
        return [tok for tok in s.split(";") if tok.strip()]
    return s.split()


def inspect_lidar_file(filepath: str | Path) -> dict:
    """Fast header/sample inspect of ``.las``, ``.laz``, ``.e57``, ``.xyz``, or ``.pts`` (never reads multi-GB ASCII whole)."""
    p = Path(filepath)
    ext = p.suffix.lower()
    if ext in {".las", ".laz"}:
        return inspect_las_header(p)
    if ext == ".e57":
        return inspect_e57_header(p)
    if ext in {".xyz", ".pts", ".txt", ".asc"}:
        fsize = p.stat().st_size
        sample_cnt = 0
        sample_bytes = 0
        mn = [float("inf")] * 3
        mx = [float("-inf")] * 3
        eof = False
        with p.open("rb") as f:
            for _ in range(4096):
                raw_ln = f.readline()
                if not raw_ln:
                    eof = True
                    break
                sample_bytes += len(raw_ln)
                parts = _split_ascii_line(raw_ln.decode("utf-8", errors="replace"))
                if len(parts) < 3:
                    continue
                try:
                    x, y, z = float(parts[0]), float(parts[1]), float(parts[2])
                except ValueError:
                    continue
                sample_cnt += 1
                for k, v in enumerate((x, y, z)):
                    mn[k] = min(mn[k], v)
                    mx[k] = max(mx[k], v)
        est_cnt = sample_cnt if eof else (int(round(sample_cnt * (fsize / max(sample_bytes, 1)))) if sample_cnt else 0)
        return {
            "format": ext.lstrip(".").upper(),
            "point_count": est_cnt,
            "point_count_estimated": not eof,
            "bounds_min": mn if sample_cnt else [0.0, 0.0, 0.0],
            "bounds_max": mx if sample_cnt else [0.0, 0.0, 0.0],
            "file_bytes": fsize,
        }
    raise ValueError(f"Unsupported LiDAR format: {ext!r} (supported: .las, .laz, .e57, .xyz, .pts)")


def choose_scene_geo_origin(bounds_min, bounds_max, existing_origin=None):
    """Select or reuse a scene-shared float64 georeference origin rounded to 100 m."""
    if existing_origin is not None and len(existing_origin) == 3:
        return [float(existing_origin[0]), float(existing_origin[1]), float(existing_origin[2])]
    cx = 0.5 * (float(bounds_min[0]) + float(bounds_max[0]))
    cy = 0.5 * (float(bounds_min[1]) + float(bounds_max[1]))
    cz = float(bounds_min[2])
    if max(abs(cx), abs(cy)) < 500.0:
        return [0.0, 0.0, 0.0]
    return [math.floor(cx / 100.0) * 100.0, math.floor(cy / 100.0) * 100.0, math.floor(cz / 10.0) * 10.0]


def load_lidar_points_float64(filepath: str | Path, *, max_points: int = 500000, scene_origin=None):
    """Streaming LiDAR loader: subtracts ``scene_origin`` in float64 BEFORE float32 cast (zero OOM, zero UTM jitter)."""
    p = Path(filepath)
    ext = p.suffix.lower()
    cap = max(16, int(max_points))

    if ext in {".las", ".laz"}:
        hdr = inspect_las_header(p)
        n_tot = hdr["point_count"]
        if n_tot <= 0:
            raise ValueError("LAS/LAZ file contains zero points.")
        stride = max(1, (n_tot + cap - 1) // cap)
        if hdr["is_laz"]:
            if has_laz_backend() is None:
                raise RuntimeError(
                    "Compressed .LAZ requires optional 'laspy' with a LAZ backend ('lazrs' or 'laszip'); uncompressed .LAS 1.2-1.4 works natively."
                )
            import laspy  # type: ignore

            pts_chunks, cls_chunks, rgb_chunks = [], [], []
            has_rgb = False
            offset_mod = 0
            try:
                with laspy.open(str(p)) as lf:
                    for chunk in lf.chunk_iterator(1_000_000):
                        clen = len(chunk)
                        if clen == 0:
                            continue
                        first = (stride - (offset_mod % stride)) % stride
                        offset_mod += clen
                        if first >= clen:
                            continue
                        sl = slice(first, clen, stride)
                        pts_chunks.append(np.column_stack([chunk.x[sl], chunk.y[sl], chunk.z[sl]]).astype(np.float64))
                        if hasattr(chunk, "classification"):
                            c_raw = np.asarray(chunk.classification[sl], dtype=np.int32)
                            cls_chunks.append(c_raw & 0x1F if hdr["point_format"] < 6 else c_raw)
                        else:
                            cls_chunks.append(np.zeros(len(pts_chunks[-1]), dtype=np.int32))
                        if hasattr(chunk, "red"):
                            has_rgb = True
                            rgb_chunks.append(np.column_stack([chunk.red[sl], chunk.green[sl], chunk.blue[sl]]).astype(np.float32))
            except Exception as exc:
                raise RuntimeError(f"Failed decoding LAZ file '{p.name}': {exc}") from exc
            if not pts_chunks:
                raise ValueError("LAZ file decoded zero points.")
            pts64 = np.concatenate(pts_chunks, axis=0)
            cls_arr = np.concatenate(cls_chunks, axis=0)
            rgb_arr = None
            if has_rgb and len(rgb_chunks) == len(pts_chunks):
                raw_rgb = np.concatenate(rgb_chunks, axis=0)
                denom = 255.0 if float(raw_rgb.max()) <= 255.0 else 65535.0
                rgb_arr = _srgb_to_linear_np(raw_rgb / denom)
        else:
            rec_len = hdr["record_length"]
            off = hdr["offset_to_data"]
            mm = np.memmap(str(p), dtype=np.uint8, mode="r", offset=off, shape=(n_tot, rec_len))
            try:
                sub = np.array(mm[::stride], copy=True, order="C")
            finally:
                raw_mm = getattr(mm, "_mmap", None)
                if raw_mm is not None:
                    try:
                        raw_mm.close()
                    except Exception:
                        pass
                del mm
            xyz_i32 = np.frombuffer(sub[:, :12].tobytes(), dtype="<i4").reshape(-1, 3)
            sc = np.asarray(hdr["scale"], dtype=np.float64)
            of = np.asarray(hdr["offset"], dtype=np.float64)
            pts64 = xyz_i32.astype(np.float64) * sc[None, :] + of[None, :]
            cls_off = 16 if hdr["point_format"] >= 6 else 15
            if rec_len > cls_off:
                raw_cls = sub[:, cls_off].astype(np.int32)
                # PDRF 0..5 store synthetic/keypoint/withheld flags in upper 3 bits -> mask & 0x1F
                cls_arr = (raw_cls & 0x1F) if hdr["point_format"] < 6 else raw_cls
            else:
                cls_arr = np.zeros(len(pts64), dtype=np.int32)
            rgb_arr = None
            rgb_off_map = {2: 20, 3: 28, 5: 28, 7: 30, 8: 30, 10: 30}
            ro = rgb_off_map.get(hdr["point_format"])
            if ro is not None and rec_len >= ro + 6:
                rgb_u16 = np.frombuffer(sub[:, ro : ro + 6].tobytes(), dtype="<u2").reshape(-1, 3)
                # Many LAS writers write 8-bit values into 16-bit fields; detect max <= 255 once per cloud!
                denom = 255.0 if int(rgb_u16.max()) <= 255 else 65535.0
                rgb_arr = _srgb_to_linear_np(rgb_u16.astype(np.float32) / denom)
        total_read = n_tot
        bmin, bmax = hdr["bounds_min"], hdr["bounds_max"]
        if all(abs(v) < 1e-12 for v in bmin) and all(abs(v) < 1e-12 for v in bmax) and len(pts64):
            bmin = pts64.min(axis=0).tolist()
            bmax = pts64.max(axis=0).tolist()
    elif ext in {".xyz", ".pts", ".txt", ".asc"}:
        # Two-pass streaming ASCII reader: pass 1 fast binary newline count (O(1) RAM), pass 2 preallocated float64 array!
        total_lines = 0
        with p.open("rb") as fb:
            while True:
                buf = fb.read(1024 * 1024)
                if not buf:
                    break
                total_lines += buf.count(b"\n")
        total_lines = max(total_lines + 1, 1)
        stride = max(1, (total_lines + cap - 1) // cap)
        alloc = min(cap + 16, (total_lines + stride - 1) // stride + 16)
        pts_buf = np.empty((alloc, 3), dtype=np.float64)
        rgb_buf = np.empty((alloc, 3), dtype=np.float32)
        kept_i = 0
        valid_seen = 0
        rgb_valid_cnt = 0
        has_neg_rgb = False
        with p.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = _split_ascii_line(line)
                if len(parts) < 3:
                    continue
                try:
                    x, y, z = float(parts[0]), float(parts[1]), float(parts[2])
                except ValueError:
                    continue
                take = (valid_seen % stride) == 0
                valid_seen += 1
                if not take:
                    continue
                if kept_i >= len(pts_buf):
                    pts_buf = np.resize(pts_buf, (len(pts_buf) * 2, 3))
                    rgb_buf = np.resize(rgb_buf, (len(rgb_buf) * 2, 3))
                pts_buf[kept_i] = (x, y, z)
                if len(parts) >= 6:
                    try:
                        r, g, b = float(parts[-3]), float(parts[-2]), float(parts[-1])
                        if r < 0.0 or g < 0.0 or b < 0.0:
                            has_neg_rgb = True
                        rgb_buf[kept_i] = (r, g, b)
                        rgb_valid_cnt += 1
                    except ValueError:
                        pass
                kept_i += 1
        total_read = valid_seen
        if total_read == 0 or kept_i == 0:
            raise ValueError("ASCII point cloud contains zero valid XYZ points.")
        pts64 = pts_buf[:kept_i].copy()
        cls_arr = np.zeros(kept_i, dtype=np.int32)
        # Decide ASCII color scale ONCE per file (and ignore 6-column signed normals!)
        rgb_arr = None
        if rgb_valid_cnt == kept_i and not has_neg_rgb:
            raw_c = rgb_buf[:kept_i]
            cmax = float(raw_c.max())
            scale_c = 65535.0 if cmax > 255.0 else (255.0 if cmax > 1.0 else 1.0)
            rgb_arr = _srgb_to_linear_np(raw_c / scale_c)
        bmin = pts64.min(axis=0).tolist()
        bmax = pts64.max(axis=0).tolist()
    else:
        raise ValueError(f"Direct point import unsupported for {ext!r}; use INSPECT for .E57 or convert to .LAS/.XYZ.")

    origin = choose_scene_geo_origin(bmin, bmax, existing_origin=scene_origin)
    orig_arr = np.asarray(origin, dtype=np.float64)
    # Subtract double-precision origin BEFORE casting to float32 -> zero UTM float jitter!
    local64 = pts64 - orig_arr[None, :]
    local32 = local64.astype(np.float32)
    max_abs = float(np.max(np.abs(local32))) if len(local32) else 0.0
    ulp_m = float(np.spacing(np.float32(max(max_abs, 1.0))))
    return {
        "points_local32": local32,
        "classification": cls_arr,
        "rgb": rgb_arr,
        "origin": origin,
        "points_read": int(total_read),
        "points_kept": int(len(local32)),
        "precision_mm": round(ulp_m * 1000.0, 5),
    }


__all__ = (
    "choose_scene_geo_origin",
    "has_laz_backend",
    "inspect_e57_header",
    "inspect_las_header",
    "inspect_lidar_file",
    "load_lidar_points_float64",
    "read_e57_logical_slice",
)
