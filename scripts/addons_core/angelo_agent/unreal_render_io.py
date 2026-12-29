# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scratch workspace staging and worker-safe PNG decoding for Unreal 5.9 rendering.

Standard library (+ optional NumPy acceleration); no ``bpy`` and no ``imbuf``. Safe to call from
background worker threads without touching Blender's main-thread state or OCIO globals.
Contract: doc/angelo/unreal_render.rst.
"""

import array
import json
import os
import shutil
import struct
import sys
import tempfile
import zlib
from pathlib import Path

from . import unreal_render_math as umath

BRIDGE_SOURCE = Path(__file__).with_name("unreal_plugin") / "AngeloRender" / "angelo_render_bridge.py"
SCRATCH_PREFIX = "ang_ue_"   # Short prefix so macOS Unreal DDC paths stay well under 119 characters.
_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def write_atomic_json(path, payload):
    """Write ``payload`` as compact UTF-8 JSON via a sibling temp file and atomic rename."""
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    tmp.write_bytes(data)
    from . import shared_replace
    shared_replace.replace(tmp, path)


def _uproject_payload():
    return {
        "FileVersion": 3,
        "EngineAssociation": "5.9",
        "Category": "AngeloRender",
        "Description": "Temporary scratch host project for Angelo Unreal 5.9 rendering",
        "Plugins": [
            {"Name": "Interchange", "Enabled": True},
            {"Name": "InterchangeEditor", "Enabled": True},
            {"Name": "PythonScriptPlugin", "Enabled": True},
            {"Name": "EditorScriptingUtilities", "Enabled": True},
        ],
    }


def _default_engine_ini():
    return (
        "[/Script/EngineSettings.GameMapsSettings]\n"
        "GameDefaultMap=/Engine/Maps/Entry.Entry\n"
        "EditorStartupMap=/Engine/Maps/Entry.Entry\n"
        "\n"
        "[/Script/Engine.RendererSettings]\n"
        "r.DynamicGlobalIlluminationMethod=1\n"
        "r.ReflectionMethod=1\n"
        "r.GenerateMeshDistanceFields=True\n"
        "r.Shadow.Virtual.Enable=1\n"
        "r.DefaultFeature.AutoExposure=False\n"
        "r.DefaultFeature.MotionBlur=False\n"
        "\n"
        "[/Script/WindowsTargetPlatform.WindowsTargetSettings]\n"
        "DefaultGraphicsRHI=DefaultGraphicsRHI_DX12\n"
        "+D3D12TargetedShaderFormats=PCD3D_SM6\n"
        "\n"
        "[AgentEditor.Plugins]\n"
        "+EnablePresets=import\n"
        "+EnablePresets=python\n"
    )


def prepare_scratch_workspace(bridge_source=None, base_dir=None):
    """Create an owner-only short scratch workspace with ``.uproject``, config, DDC, and MIT bridge script."""
    root = Path(tempfile.mkdtemp(prefix=SCRATCH_PREFIX, dir=base_dir))
    if sys.platform != "win32":
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
    (root / "Config").mkdir(parents=True, exist_ok=True)
    py_dir = root / "Content" / "Python"
    py_dir.mkdir(parents=True, exist_ok=True)
    ddc_dir = root / "ddc"
    ddc_dir.mkdir(parents=True, exist_ok=True)

    project_path = root / "AngeloRenderHost.uproject"
    write_atomic_json(project_path, _uproject_payload())
    (root / "Config" / "DefaultEngine.ini").write_text(_default_engine_ini(), encoding="utf-8")

    src = Path(bridge_source) if bridge_source else BRIDGE_SOURCE
    bridge_dst = py_dir / "angelo_render_bridge.py"
    if src.is_file():
        shutil.copyfile(src, bridge_dst)
    return {
        "root": str(root),
        "project": str(project_path),
        "bridge": str(bridge_dst),
        "ddc": str(ddc_dir),
        "log": str(root / "agent_editor.log"),
        "glb": str(root / "scene.glb"),
        "state": str(root / "scene_state.json"),
        "cmd": str(root / "bridge_cmd.json"),
        "result": str(root / "bridge_result.json"),
        "viewport_png": str(root / "viewport.png"),
        "final_png": str(root / "final.png"),
    }


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def sweep_orphaned_scratch_dirs(base_dir=None, *, max_age_s=86400.0):
    """Remove stale crashed Unreal scratch temp folders (``ang_ue_*``) older than ``max_age_s``."""
    import time
    root = Path(base_dir) if base_dir else Path(tempfile.gettempdir())
    if not root.is_dir():
        return 0
    now = time.time()
    cutoff = float(max_age_s)
    removed = 0
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                if not entry.name.startswith(SCRATCH_PREFIX):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    if (now - entry.stat(follow_symlinks=False).st_mtime) >= cutoff:
                        shutil.rmtree(entry.path, ignore_errors=True)
                        removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed


def _unfilter_scanlines(raw, width, height, bpp):
    stride = width * bpp
    expected = height * (1 + stride)
    if len(raw) < expected:
        raise ValueError("Truncated PNG image data")
    # v3.1.0: Vectorized NumPy fast path for common PNG filter types (None=0, Sub=1, Up=2)
    # eliminates 8M-iteration Python loops on 4K renders!
    try:
        import numpy as np
        mat = np.frombuffer(raw, dtype=np.uint8, count=expected).reshape(height, 1 + stride)
        flts = mat[:, 0]
        if np.all(flts == 0):
            return [memoryview(mat[r, 1:]) for r in range(height)]
        if np.all((flts == 0) | (flts == 1) | (flts == 2)):
            out = mat[:, 1:].copy()
            for r in range(height):
                f = int(flts[r])
                if f == 2 and r > 0:
                    out[r] = (out[r].astype(np.uint16) + out[r - 1].astype(np.uint16)).astype(np.uint8)
                elif f == 1:
                    # Exact cumulative sum per channel stride (bpp bytes per pixel); uint8 wraps mod 256.
                    row_px = out[r].reshape(width, bpp)
                    out[r] = np.cumsum(row_px, axis=0, dtype=np.uint8).ravel()
            return [memoryview(out[r]) for r in range(height)]
    except Exception:
        pass
    rows = []
    prev = bytearray(stride)
    pos = 0
    for _ in range(height):
        flt = raw[pos]
        pos += 1
        cur = bytearray(raw[pos:pos + stride])
        pos += stride
        if flt == 1:   # Sub
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 0xFF
        elif flt == 2:   # Up
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 0xFF
        elif flt == 3:   # Average
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif flt == 4:   # Paeth
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                up_left = prev[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + _paeth(left, prev[i], up_left)) & 0xFF
        elif flt != 0:
            raise ValueError(f"Unsupported PNG filter type {flt}")
        rows.append(cur)
        prev = cur
    return rows


def decode_png_linear_rgba(png_path):
    """Decode an 8-bit non-interlaced RGB/RGBA PNG into bottom-up linear float32 RGBA without ``bpy``/``imbuf``.

    Returns ``(width, height, flat_float32_sequence)`` where the sequence is a 1D ``numpy.ndarray`` when
    NumPy is installed, or an ``array.array('f')`` otherwise.
    """
    from . import shared_replace
    data = shared_replace.read_bytes(png_path)
    if len(data) < 33 or data[:8] != _PNG_SIG:
        raise ValueError(f"Not a valid PNG file: {png_path}")
    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    idat = bytearray()
    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        pos += 8
        chunk = data[pos:pos + length]
        pos += length + 4   # Skip CRC
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunk[:13])
        elif ctype == b"IDAT":
            idat += chunk
        elif ctype == b"IEND":
            break
    if bit_depth != 8 or interlace != 0 or color_type not in (2, 6) or width <= 0 or height <= 0:
        raise ValueError(
            f"Unsupported PNG format (w={width}, h={height}, depth={bit_depth}, color={color_type}, interlace={interlace})"
        )
    bpp = 4 if color_type == 6 else 3
    rows = _unfilter_scanlines(zlib.decompress(bytes(idat)), width, height, bpp)
    # PNG is top-to-bottom; Blender GPU textures & RenderPass expect bottom-to-top.
    rows.reverse()
    lut = umath._SRGB_LUT
    try:
        import numpy as np
        table = np.array(lut, dtype=np.float32)
        joined = np.frombuffer(b"".join(rows), dtype=np.uint8).reshape((height, width, bpp))
        out = np.empty((height, width, 4), dtype=np.float32)
        out[:, :, 0] = table[joined[:, :, 0]]
        out[:, :, 1] = table[joined[:, :, 1]]
        out[:, :, 2] = table[joined[:, :, 2]]
        if bpp == 4:
            out[:, :, 3] = joined[:, :, 3].astype(np.float32) * (1.0 / 255.0)
        else:
            out[:, :, 3] = 1.0
        return width, height, out.reshape(-1)
    except ImportError:
        floats = array.array("f")
        for row in rows:
            if bpp == 4:
                for i in range(0, len(row), 4):
                    floats.extend((lut[row[i]], lut[row[i + 1]], lut[row[i + 2]], row[i + 3] / 255.0))
            else:
                for i in range(0, len(row), 3):
                    floats.extend((lut[row[i]], lut[row[i + 1]], lut[row[i + 2]], 1.0))
        return width, height, floats
