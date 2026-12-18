# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Facade for curved NURBS/STEP/IGES tessellation, OpenNURBS binary .3dm I/O & host DWG converter execution."""

import math
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from . import owned_paths
from .cad_3dm_chunks import (
    ON_UUID_BREP,
    ON_UUID_LINE_CURVE,
    ON_UUID_MESH,
    ON_UUID_NURBS_CURVE,
    ON_UUID_NURBS_SURFACE,
    ON_UUID_POINT_CLOUD,
    ON_UUID_POLYLINE_CURVE,
    TCODE_ANONYMOUS_CHUNK,
    TCODE_COMMENTBLOCK,
    TCODE_CRC,
    TCODE_ENDOFFILE,
    TCODE_ENDOFFILE_GOO,
    TCODE_ENDOFTABLE,
    TCODE_OBJECT_RECORD,
    TCODE_OBJECT_RECORD_END,
    TCODE_OBJECT_RECORD_TYPE,
    TCODE_OBJECT_TABLE,
    TCODE_OPENNURBS_CLASS,
    TCODE_OPENNURBS_CLASS_DATA,
    TCODE_OPENNURBS_CLASS_END,
    TCODE_OPENNURBS_CLASS_USERDATA,
    TCODE_OPENNURBS_CLASS_UUID,
    TCODE_SHORT,
    _MAX_3DM_ELEMENTS,
    _MAX_CAD_OUT_BYTES,
    _MAX_DECOMPRESS_BYTES,
    _bounded_zlib_decompress,
    inspect_3dm_header,
)
from .cad_3dm_geometry import _parse_opennurbs_3dm_chunks
from .cad_3dm_writer import write_3dm_binary
from .cad_dwg_detect import DWG_VERSION_MAP, extract_dwg_dxf_fallback, inspect_dwg_header
from .cad_nurbs_eval import (
    _Vec3,
    _fvals,
    _split_step_args,
    _step_bool,
    _step_ref,
    _step_refs,
    eval_nurbs_curve,
    eval_nurbs_surface,
    parse_iges_nurbs_surface,
)
from .cad_step_trim import parse_step_curved_entities
from .v300_path_guard import require_read_path


def parse_3dm_binary(raw_bytes, scale, segs=32):
    """Parse OpenNURBS .3dm binary files (rhino3dm fast path, v2-v8 chunk hierarchy, zlib buffers, plus ON_MESH_ASCII / ONMS)."""
    # 1. Backward-compatible synthetic ON_MESH_ASCII fixture
    marker = b"ON_MESH_ASCII:"
    idx = raw_bytes.find(marker)
    if idx != -1:
        block = raw_bytes[idx + len(marker):].decode("utf-8", errors="ignore")
        v_list, f_list = [], []
        for ln in block.splitlines():
            parts = ln.strip().split()
            if not parts:
                continue
            if parts[0] == "v" and len(parts) >= 4 and len(v_list) < _MAX_3DM_ELEMENTS:
                try:
                    pt = (float(parts[1]) * scale, float(parts[2]) * scale, float(parts[3]) * scale)
                except ValueError:
                    continue
                if all(math.isfinite(c) for c in pt):
                    v_list.append(pt)
            elif parts[0] == "f" and len(parts) >= 4 and len(f_list) < _MAX_3DM_ELEMENTS:
                try:
                    f_idx = [int(x) for x in parts[1:]]
                except ValueError:
                    continue
                if all(0 <= vi < len(v_list) for vi in f_idx):
                    f_list.append(f_idx)
        if v_list:
            return v_list, f_list, []

    # 2. Optional rhino3dm fast path + unified OpenNURBS v2-v8 binary chunk parser
    from .cad_3dm_opennurbs import parse_opennurbs_3dm

    on_v, on_f, on_e = parse_opennurbs_3dm(raw_bytes, scale, segs=segs)
    if on_v:
        return on_v, on_f, on_e

    # 3. Backward-compatible ONMS binary shortcut (raw or zlib-compressed)
    blobs = [raw_bytes]
    pos_z = raw_bytes.find(b"\x78\x9c")
    if pos_z != -1:
        out_z, _ = _bounded_zlib_decompress(raw_bytes[pos_z:])
        if out_z:
            blobs.append(out_z)
    for blob in blobs:
        m_pos = blob.find(b"ONMS")
        if m_pos != -1 and m_pos + 12 <= len(blob):
            nv, nf = struct.unpack_from("<II", blob, m_pos + 4)
            end_v = m_pos + 12 + nv * 12
            end_f = end_v + nf * 16
            if 0 < nv <= _MAX_3DM_ELEMENTS and 0 <= nf <= _MAX_3DM_ELEMENTS and end_f <= len(blob):
                verts = [tuple(c * scale for c in struct.unpack_from("<fff", blob, m_pos + 12 + i * 12)) for i in range(nv)]
                if not all(all(math.isfinite(c) for c in v) for v in verts):
                    return [], [], []
                faces = []
                for j in range(nf):
                    a, b, c, d = struct.unpack_from("<iiii", blob, end_v + j * 16)
                    if all(0 <= vi < nv for vi in (a, b, c)):
                        faces.append([a, b, c] if (d < 0 or d == c or d >= nv) else [a, b, c, d])
                return verts, faces, []
    return [], [], []


def detect_dwg_converters():
    """Detect installed and runnable external DWG-to-DXF converters (dwg2dxf, ODAFileConverter, dwgread)."""
    found = []
    candidates = [
        ("dwg2dxf", shutil.which("dwg2dxf")),
        ("ODAFileConverter", shutil.which("ODAFileConverter") or (
            "/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter"
            if Path("/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter").is_file()
            else None
        )),
        ("dwgread", shutil.which("dwgread")),
    ]
    for name, exe in candidates:
        if not exe:
            continue
        try:
            owned_paths.require_runnable(exe)
        except PermissionError:
            continue
        found.append((name, exe))
    return found


def convert_binary_dwg_to_dxf_text(filepath):
    """Convert binary DWG to ASCII DXF via dwg2dxf, ODAFileConverter, or dwgread if available on host."""
    if not filepath:
        return None
    fp = require_read_path(filepath)
    if not fp.is_file() or str(fp).startswith("-"):
        return None
    converters = detect_dwg_converters()
    if not converters:
        return None
    for tool_name, exe in converters:
        with tempfile.TemporaryDirectory(prefix="angelo-dwg-") as td:
            td_path = Path(td)
            out_dxf = td_path / "converted.dxf"
            if tool_name == "dwg2dxf":
                cmd = [exe, "-o", str(out_dxf), str(fp)]
            elif tool_name == "ODAFileConverter":
                in_dir = td_path / "in"
                out_dir = td_path / "out"
                in_dir.mkdir(exist_ok=True)
                out_dir.mkdir(exist_ok=True)
                staged_in = in_dir / "input.dwg"
                shutil.copy2(fp, staged_in)
                out_dxf = out_dir / "input.dxf"
                cmd = [exe, str(in_dir), str(out_dir), "ACAD2018", "DXF", "0", "1"]
            else:  # dwgread
                cmd = [exe, "-O", "DXF", "-o", str(out_dxf), str(fp)]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=td, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=30, check=False,
                )
            except (subprocess.TimeoutExpired, OSError):
                continue
            if proc.returncode == 0 and out_dxf.is_file() and out_dxf.stat().st_size <= _MAX_CAD_OUT_BYTES:
                return out_dxf.read_text(encoding="utf-8", errors="ignore")
    return None
