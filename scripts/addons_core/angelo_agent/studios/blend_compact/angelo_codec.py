# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reversible SDNA-aware ``.angelo`` scene codec & stock-compatible Zstd helpers.

100% cross-platform (macOS, Windows, Linux): uses Python stdlib + NumPy + Blender's
bundled ``zstandard`` library with zero external CLI binaries.

Every ``.angelo`` file embeds a 32-byte SHA-256 digest of the exact uncompressed
``.blend`` byte stream and verifies bit-exact reconstruction on decode and verify.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import stat
import struct
import tempfile
import threading
import time

from .analyzer import (
    ANGELO_BUNDLE_MAGIC,
    ANGELO_BUNDLE_MANIFEST,
    ANGELO_MAGIC,
    DEFAULT_MAX_DECOMPRESS_BYTES,
    DEFAULT_MAX_DECOMPRESS_RATIO,
    MAX_BLEND_BLOCKS,
    MAX_BUNDLE_MEMBERS,
    MAX_HEADER_LEN,
    MAX_MANIFEST_BYTES,
    canonical_member_key,
    check_member_path_collisions,
    decompress_zstd_bytes,
    is_angelo_bundle_file_fast,
    is_angelo_single_file_fast,
    min_blender_version_for_blend,
    parse_blend_blocks,
    read_blend_raw_bytes,
    resolve_contained_path,
    sanitize_rel_posix_path,
    validate_sha256_hex,
)

# Stock Blender ZstdReader uses default ZSTD_DCtx (windowLogMax = 27 -> 128 MiB)
# and kZstdReaderCacheMaxBytes = 16 MiB (frames > 16 MiB drop out of seek cache).
STOCK_BLENDER_MAX_WINDOW_LOG = 27
DEFAULT_SEEK_FRAME_MB = 4
MAX_SEEK_FRAME_MB = 15

# Per-block 100% bit-exact reversible filter IDs.
FILT_RAW = 0
FILT_SHUFFLE4 = 1
FILT_INT32_DELTA_SHUFFLE4 = 2
FILT_F32_S2_DELTA_SHUFFLE4 = 3
FILT_F32_S3_DELTA_SHUFFLE4 = 4
FILT_F32_S4_DELTA_SHUFFLE4 = 5
FILT_KE_XOR_SHUFFLE4 = 6
FILT_MDEFORMVERT_COL = 7
FILT_MDEFORMWEIGHT_COL = 8
FILT_SHUFFLE2 = 9

# Header flags bitmask (backward compatible: flags==0 decodes with 4-byte metadata shuffle).
FLAG_SHUFFLE8_METADATA = 1 << 0

# Blender ID block owners containing large numeric arrays (Mesh, Action, PointCloud,
# GreasePencil v3/legacy, Curve, Curves/Hair, Volume, Lattice, Armature, PaintCurve).
_NUMERIC_OWNERS = frozenset({
    b"ME\x00\x00",
    b"AC\x00\x00",
    b"PT\x00\x00",
    b"GP\x00\x00",
    b"GD\x00\x00",
    b"CU\x00\x00",
    b"CV\x00\x00",
    b"VO\x00\x00",
    b"LT\x00\x00",
    b"AR\x00\x00",
    b"PC\x00\x00",
})

_COMPANION_ASSET_EXTS = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".avif", ".exr", ".hdr", ".tif", ".tiff", ".tga", ".bmp",
    ".mp4", ".mov", ".mkv", ".webm", ".wav", ".mp3", ".flac", ".ogg",
    ".vdb", ".abc", ".usd", ".usda", ".usdc", ".usdz", ".fbx", ".glb", ".gltf", ".obj",
    ".ttf", ".otf", ".ttc", ".ies", ".cube", ".ocio",
})

_CONCURRENT_ROLE_TOKENS = frozenset({"part", "parts", "worker", "workers", "concurrent", "slice", "slices"})
_LIBRARY_ROLE_TOKENS = frozenset({"lib", "libs", "library", "libraries", "asset", "assets", "shared", "deps"})
_MAIN_NAME_TOKENS = frozenset({"main", "master", "scene", "shot", "index", "root"})

_NUM_SECTIONS = 14
_HEADER_FMT = "<BBHHIQ"  # kind_id, endian_id, flags, header_len, n_blk, raw_blend_len
_HEADER_SIZE = struct.calcsize(_HEADER_FMT)
_UMASK_LOCK = threading.Lock()


def _default_file_mode() -> int:
    if os.name == "nt":
        return 0o666
    with _UMASK_LOCK:
        cur = os.umask(0o022)
        os.umask(cur)
    return 0o666 & ~cur


def _paths_overlap(src: Path, dst: Path) -> bool:
    """Return True if ``src`` and ``dst`` are identical or ``dst`` lies inside ``src``."""
    try:
        s_res = src.resolve()
        d_res = dst.resolve()
    except OSError:
        return False
    if s_res == d_res:
        return True
    try:
        d_res.relative_to(s_res)
        return True
    except ValueError:
        return False


def _create_sibling_temp(target: Path) -> tuple[str, int | None]:
    """Create an exclusive sibling temp file honoring Angelo's native C write guard when active."""
    tmp_leaf = f".angelo_tmp_{secrets.token_hex(6)}"
    try:
        from ... import owned_paths

        if getattr(owned_paths, "_CREATE_BESIDE", None) is not None:
            made = owned_paths.create_beside(target, tmp_leaf)
            return str(made), None
    except ImportError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_tmp_", dir=str(target.parent))
    return tmp_name, fd


def atomic_write_bytes(
    dst: str | os.PathLike[str],
    payload: bytes,
    *,
    overwrite: bool = False,
) -> Path:
    """Atomically write ``payload`` to ``dst`` via a sibling temp file + ``os.replace``.

    Refuses symlinks, directories, and pre-existing targets unless ``overwrite=True``.
    Preserves existing POSIX permissions (or normal umask ``0o666 & ~umask``) so outputs
    work properly on shared studio drives.
    """
    target = Path(dst)
    if target.is_symlink() or getattr(target, "is_junction", lambda: False)():
        raise ValueError(f"Refusing to overwrite symlink output path: {target}")
    if target.exists() and target.is_dir():
        raise IsADirectoryError(f"Output path is an existing directory, not a file: {target}")
    existed = target.exists()
    if existed and not overwrite:
        raise FileExistsError(
            f"Output file already exists: {target}. Pass overwrite=True (or --force) to replace it."
        )

    desired_mode = stat.S_IMODE(target.stat().st_mode) if (existed and os.name != "nt") else _default_file_mode()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_name, fd = _create_sibling_temp(target)
    try:
        if fd is not None:
            with os.fdopen(fd, "wb") as f:
                f.write(payload)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
        else:
            with open(tmp_name, "wb") as f:
                f.write(payload)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
        if os.name != "nt":
            try:
                os.chmod(tmp_name, desired_mode)
            except OSError:
                pass
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def write_seekable_zstd_bytes(
    raw_blend: bytes,
    *,
    frame_size: int = DEFAULT_SEEK_FRAME_MB * 1024 * 1024,
    level: int = 19,
) -> bytes:
    """Compress ``raw_blend`` into Blender's exact seekable Zstd format (frames clamped <= 15 MiB for cache hit)."""
    import zstandard as zstd  # type: ignore

    lvl = max(1, min(22, int(level)))
    fsize = max(1024 * 1024, min(MAX_SEEK_FRAME_MB * 1024 * 1024, int(frame_size)))
    params = zstd.ZstdCompressionParameters.from_level(lvl, threads=-1)
    cctx = zstd.ZstdCompressor(compression_params=params)

    out = io.BytesIO()
    frames: list[tuple[int, int]] = []
    n = len(raw_blend)
    pos = 0
    while pos < n:
        chunk = raw_blend[pos : pos + fsize]
        pos += len(chunk)
        comp = cctx.compress(chunk)
        out.write(comp)
        frames.append((len(comp), len(chunk)))

    # Blender filereader_zstd.cc seek-table skippable frame spec:
    # magic 0x184D2A5E, table_size, [(comp_size, uncomp_size)...], num_frames, flags=0, footer 0x8F92EAB1
    num_frames = len(frames)
    table_size = num_frames * 8 + 9
    out.write(struct.pack("<II", 0x184D2A5E, table_size))
    for csz, usz in frames:
        out.write(struct.pack("<II", csz, usz))
    out.write(struct.pack("<IBI", num_frames, 0, 0x8F92EAB1))
    return out.getvalue()


def write_max_zstd_bytes(
    raw_blend: bytes,
    *,
    level: int = 19,
    window_log: int = STOCK_BLENDER_MAX_WINDOW_LOG,
) -> bytes:
    """Compress ``raw_blend`` as a single Zstd LDM frame clamped to stock Blender's 128 MiB window."""
    import zstandard as zstd  # type: ignore

    lvl = max(1, min(22, int(level)))
    wlog = max(10, min(STOCK_BLENDER_MAX_WINDOW_LOG, int(window_log)))
    params = zstd.ZstdCompressionParameters.from_level(
        lvl, window_log=wlog, enable_ldm=True, threads=-1
    )
    cctx = zstd.ZstdCompressor(compression_params=params)
    return cctx.compress(raw_blend)


# ---------------------------------------------------------------------------
# Bit-Exact Reversible Byte-Plane & Columnar Filters (Explicit Little-Endian)
# ---------------------------------------------------------------------------

def _shuffle2(buf: bytes) -> bytes:
    import numpy as np

    a = np.frombuffer(buf, dtype=np.uint8).reshape(-1, 2)
    return np.ascontiguousarray(a.T).tobytes()


def _unshuffle2(buf: bytes) -> bytes:
    import numpy as np

    n2 = len(buf) // 2
    a = np.frombuffer(buf, dtype=np.uint8).reshape(2, n2)
    return np.ascontiguousarray(a.T).tobytes()


def _shuffle4(buf: bytes) -> bytes:
    import numpy as np

    a = np.frombuffer(buf, dtype=np.uint8).reshape(-1, 4)
    return np.ascontiguousarray(a.T).tobytes()


def _unshuffle4(buf: bytes) -> bytes:
    import numpy as np

    n4 = len(buf) // 4
    a = np.frombuffer(buf, dtype=np.uint8).reshape(4, n4)
    return np.ascontiguousarray(a.T).tobytes()


def _shuffle8(buf: bytes) -> bytes:
    import numpy as np

    a = np.frombuffer(buf, dtype=np.uint8).reshape(-1, 8)
    return np.ascontiguousarray(a.T).tobytes()


def _unshuffle8(buf: bytes) -> bytes:
    import numpy as np

    n8 = len(buf) // 8
    a = np.frombuffer(buf, dtype=np.uint8).reshape(8, n8)
    return np.ascontiguousarray(a.T).tobytes()


def _delta_int32_shuffle4(buf: bytes) -> bytes:
    import numpy as np

    a = np.frombuffer(buf, dtype="<u4")
    d = np.empty_like(a)
    d[0] = a[0]
    d[1:] = a[1:] - a[:-1]
    return _shuffle4(d.tobytes())


def _undelta_int32_unshuffle4(buf: bytes) -> bytes:
    import numpy as np

    raw = _unshuffle4(buf)
    d = np.frombuffer(raw, dtype="<u4")
    return np.cumsum(d, dtype="<u4").tobytes()


def _stride_delta_shuffle4(buf: bytes, stride: int) -> bytes:
    import numpy as np

    a = np.frombuffer(buf, dtype="<u4").reshape(-1, stride)
    d = np.empty_like(a)
    d[0] = a[0]
    d[1:] = a[1:] - a[:-1]
    soa = np.ascontiguousarray(d.T).tobytes()
    return _shuffle4(soa)


def _unstride_delta_unshuffle4(buf: bytes, stride: int) -> bytes:
    import numpy as np

    soa_bytes = _unshuffle4(buf)
    n_elems = len(soa_bytes) // (4 * stride)
    d = np.frombuffer(soa_bytes, dtype="<u4").reshape(stride, n_elems).T
    a = np.cumsum(d, axis=0, dtype="<u4")
    return np.ascontiguousarray(a).tobytes()


def _apply_numeric_filter(fid: int, data: bytes) -> bytes:
    if fid == FILT_RAW:
        return data
    if fid == FILT_SHUFFLE2:
        return _shuffle2(data)
    if fid == FILT_SHUFFLE4:
        return _shuffle4(data)
    if fid == FILT_INT32_DELTA_SHUFFLE4:
        return _delta_int32_shuffle4(data)
    if fid == FILT_F32_S2_DELTA_SHUFFLE4:
        return _stride_delta_shuffle4(data, 2)
    if fid == FILT_F32_S3_DELTA_SHUFFLE4:
        return _stride_delta_shuffle4(data, 3)
    if fid == FILT_F32_S4_DELTA_SHUFFLE4:
        return _stride_delta_shuffle4(data, 4)
    raise ValueError(f"Unsupported numeric filter id: {fid}")


def _extract_probe_sample(data: bytes) -> bytes:
    """Extract up to 256 KB across 16 stride-aligned (48-byte) windows BEFORE transforming.

    Probing a pre-transform multi-window sample avoids the >1 MiB shuffle blind spot (where
    slicing after shuffle inspects only noisy LSB byte-plane 0) AND cuts peak RAM 6x because
    only the winning filter ever runs on the full buffer.
    """
    n = len(data)
    if n <= 262144:
        return data
    # 48 = LCM(2, 4, 8, 12, 16) so every candidate filter alignment holds on the sample.
    align = 48
    n_win = 16
    win_len = (16384 // align) * align  # 16,368 bytes -> 261,888 bytes total
    max_start = ((n - win_len) // align) * align
    if max_start <= 0:
        return data[: (n // align) * align]
    mv = memoryview(data)
    parts: list[bytes] = []
    for k in range(n_win):
        off = int(round((k * max_start) / (n_win - 1)))
        off = (off // align) * align
        parts.append(bytes(mv[off : off + win_len]))
    return b"".join(parts)


def _choose_numeric_filter(data: bytes, probe_cctx) -> tuple[int, bytes]:
    n = len(data)
    if n < 4096 or (n % 2) != 0:
        return FILT_RAW, data

    sample = _extract_probe_sample(data)
    s_len = len(sample)
    candidate_fids: list[int] = [FILT_SHUFFLE2]
    if n % 4 == 0 and s_len % 4 == 0:
        candidate_fids.extend((FILT_SHUFFLE4, FILT_INT32_DELTA_SHUFFLE4))
    if n % 8 == 0 and s_len % 8 == 0:
        candidate_fids.append(FILT_F32_S2_DELTA_SHUFFLE4)
    if n % 12 == 0 and s_len % 12 == 0:
        candidate_fids.append(FILT_F32_S3_DELTA_SHUFFLE4)
    if n % 16 == 0 and s_len % 16 == 0:
        candidate_fids.append(FILT_F32_S4_DELTA_SHUFFLE4)

    raw_score = len(probe_cctx.compress(sample))
    best_fid = FILT_RAW
    best_score = raw_score
    for fid in candidate_fids:
        sc = len(probe_cctx.compress(_apply_numeric_filter(fid, sample)))
        # Require at least a 2% win over raw, and strict improvement over previous winner
        if sc < best_score and (best_fid != FILT_RAW or sc < raw_score * 0.98):
            best_score = sc
            best_fid = fid
    return best_fid, _apply_numeric_filter(best_fid, data)


def encode_angelo_bytes(
    raw_blend: bytes,
    *,
    zstd_level: int = 19,
    window_log: int = STOCK_BLENDER_MAX_WINDOW_LOG,
) -> tuple[bytes, dict]:
    """Encode uncompressed ``.blend`` bytes into a reversible ``.angelo`` byte payload."""
    import numpy as np
    import zstandard as zstd  # type: ignore

    t0 = time.perf_counter()
    orig_sha_bytes = hashlib.sha256(raw_blend).digest()
    header, kind, endian, version, blocks, sdna = parse_blend_blocks(raw_blend, strict=True)

    mdeformvert_nr = -1
    mdeformweight_nr = -1
    if sdna is not None:
        for i, (sname, _) in enumerate(sdna.structs):
            if sname == "MDeformVert":
                mdeformvert_nr = i
            elif sname == "MDeformWeight":
                mdeformweight_nr = i

    n_blk = len(blocks)
    codes = np.empty(n_blk, dtype="<u4")
    sdna_nrs = np.empty(n_blk, dtype="<i4")
    old_ptrs = np.empty(n_blk, dtype="<u8")
    lens = np.empty(n_blk, dtype="<i8")
    nrs = np.empty(n_blk, dtype="<i8")
    filter_ids = np.zeros(n_blk, dtype=np.uint8)
    stream_buckets = np.zeros(n_blk, dtype=np.uint8)

    stream_other = bytearray()
    stream_numeric = bytearray()
    stream_images = bytearray()
    stream_mdeform_dw_ptr = bytearray()
    stream_mdeform_meta = bytearray()
    stream_mdeform_weight_nr = bytearray()
    stream_mdeform_weight_w = bytearray()

    last_ke_basis: dict[int, bytes] = {}
    current_ke_id = 0
    probe_cctx = zstd.ZstdCompressor(level=1)

    for i, blk in enumerate(blocks):
        codes[i] = struct.unpack("<I", blk.code)[0]
        sdna_nrs[i] = blk.sdna_nr
        old_ptrs[i] = blk.old_ptr
        lens[i] = blk.length
        nrs[i] = blk.count

        if blk.code == b"KE\x00\x00":
            current_ke_id += 1
            last_ke_basis.pop(current_ke_id, None)

        data = blk.data
        owner = blk.owner_code

        # 1. MDeformVert columnar split (16 bytes on 64-bit little-endian: uint64 dw, int32 totweight, int32 flag)
        if (
            endian == "<"
            and kind in ("LargeBHead8", "SmallBHead8")
            and blk.code == b"DATA"
            and blk.sdna_nr == mdeformvert_nr
            and len(data) > 0
            and len(data) % 16 == 0
        ):
            arr = np.frombuffer(data, dtype=np.dtype([("dw", "<u8"), ("tot", "<i4"), ("flg", "<i4")]))
            dw = arr["dw"]
            dw_delta = np.empty_like(dw)
            dw_delta[0] = dw[0]
            dw_delta[1:] = dw[1:] - dw[:-1]
            stream_mdeform_dw_ptr.extend(dw_delta.tobytes())
            stream_mdeform_meta.extend(arr["tot"].tobytes())
            stream_mdeform_meta.extend(arr["flg"].tobytes())
            filter_ids[i] = FILT_MDEFORMVERT_COL
            stream_buckets[i] = 3
            continue

        # 2. MDeformWeight columnar split (8 bytes: int32 def_nr, float32 weight)
        if (
            endian == "<"
            and blk.code == b"DATA"
            and blk.sdna_nr == mdeformweight_nr
            and len(data) > 0
            and len(data) % 8 == 0
        ):
            arr = np.frombuffer(data, dtype=np.dtype([("nr", "<i4"), ("w", "<u4")]))
            stream_mdeform_weight_nr.extend(arr["nr"].tobytes())
            stream_mdeform_weight_w.extend(arr["w"].tobytes())
            filter_ids[i] = FILT_MDEFORMWEIGHT_COL
            stream_buckets[i] = 4
            continue

        # 3. Shape Key (KE) coordinate arrays: XOR against Basis + SoA 4-byte shuffle
        if (
            blk.code == b"DATA"
            and owner == b"KE\x00\x00"
            and blk.sdna_nr == 0
            and len(data) >= 4096
            and len(data) % 12 == 0
        ):
            basis = last_ke_basis.get(current_ke_id)
            if basis is None:
                last_ke_basis[current_ke_id] = data
                fid, transformed = _choose_numeric_filter(data, probe_cctx)
                filter_ids[i] = fid
                stream_numeric.extend(transformed)
                stream_buckets[i] = 1
                continue
            if len(basis) == len(data):
                a = np.frombuffer(data, dtype="<u4")
                b = np.frombuffer(basis, dtype="<u4")
                xored = np.bitwise_xor(a, b)
                soa = np.ascontiguousarray(xored.reshape(-1, 3).T).tobytes()
                stream_numeric.extend(_shuffle4(soa))
                filter_ids[i] = FILT_KE_XOR_SHUFFLE4
                stream_buckets[i] = 1
                continue

        # 4. Packed Images kept isolated so high-entropy image bytes don't pollute LZ dictionary
        if blk.code == b"DATA" and owner == b"IM\x00\x00" and blk.sdna_nr == 0 and len(data) >= 1024:
            stream_images.extend(data)
            filter_ids[i] = FILT_RAW
            stream_buckets[i] = 2
            continue

        # 5. Large numeric geometry / animation / point-cloud / GP / curve / volume / lattice buffers
        if blk.code == b"DATA" and owner in _NUMERIC_OWNERS and len(data) >= 4096:
            fid, transformed = _choose_numeric_filter(data, probe_cctx)
            filter_ids[i] = fid
            stream_numeric.extend(transformed)
            stream_buckets[i] = 1
            continue

        # 6. General structs / metadata
        stream_other.extend(data)
        filter_ids[i] = FILT_RAW
        stream_buckets[i] = 0

    old_ptr_deltas = np.empty_like(old_ptrs)
    if n_blk > 0:
        old_ptr_deltas[0] = old_ptrs[0]
        old_ptr_deltas[1:] = old_ptrs[1:] - old_ptrs[:-1]

    flags = FLAG_SHUFFLE8_METADATA
    md_dw_raw = bytes(stream_mdeform_dw_ptr)
    md_dw_ptr_shuf = _shuffle8(md_dw_raw) if len(md_dw_raw) % 8 == 0 else md_dw_raw
    md_meta_raw = bytes(stream_mdeform_meta)
    md_meta_shuf = _shuffle4(md_meta_raw) if len(md_meta_raw) % 4 == 0 else md_meta_raw
    md_wnr_raw = bytes(stream_mdeform_weight_nr)
    md_wnr_shuf = _shuffle4(md_wnr_raw) if len(md_wnr_raw) % 4 == 0 else md_wnr_raw
    md_ww_raw = bytes(stream_mdeform_weight_w)
    md_ww_shuf = _shuffle4(md_ww_raw) if len(md_ww_raw) % 4 == 0 else md_ww_raw

    inner = io.BytesIO()
    inner.write(ANGELO_MAGIC)
    kind_id = {"BHead4": 0, "SmallBHead8": 1, "LargeBHead8": 2}[kind]
    inner.write(struct.pack(_HEADER_FMT, kind_id, 0 if endian == "<" else 1, flags, len(header), n_blk, len(raw_blend)))
    inner.write(orig_sha_bytes)
    inner.write(header)

    sections = [
        codes.tobytes(),
        _shuffle4(sdna_nrs.tobytes()),
        _shuffle8(old_ptr_deltas.tobytes()),
        _shuffle8(lens.tobytes()),
        _shuffle8(nrs.tobytes()),
        filter_ids.tobytes(),
        stream_buckets.tobytes(),
        md_dw_ptr_shuf,
        md_meta_shuf,
        md_wnr_shuf,
        md_ww_shuf,
        bytes(stream_other),
        bytes(stream_numeric),
        bytes(stream_images),
    ]
    inner.write(struct.pack(f"<{_NUM_SECTIONS}Q", *[len(s) for s in sections]))
    for s in sections:
        inner.write(s)

    compressed = write_max_zstd_bytes(inner.getvalue(), level=zstd_level, window_log=window_log)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    meta = {
        "format": "angelo",
        "magic": ANGELO_MAGIC.decode("ascii"),
        "blender_version": version,
        "min_blender_version": min_blender_version_for_blend(kind, version, zstd_compressed=True),
        "bhead_kind": kind,
        "blocks_count": n_blk,
        "raw_blend_bytes": len(raw_blend),
        "angelo_bytes": len(compressed),
        "ratio_vs_raw": round(len(raw_blend) / max(1, len(compressed)), 2),
        "sha256": orig_sha_bytes.hex(),
        "elapsed_ms": round(elapsed_ms, 1),
    }
    return compressed, meta


def decode_angelo_bytes(
    angelo_bytes: bytes,
    *,
    verify_sha256: bool = True,
    max_bytes: int = DEFAULT_MAX_DECOMPRESS_BYTES,
    max_ratio: int = DEFAULT_MAX_DECOMPRESS_RATIO,
) -> tuple[bytes, dict]:
    """Decode ``.angelo`` bytes back into exact uncompressed ``.blend`` bytes with SHA-256 & bounds checks."""
    import numpy as np

    t0 = time.perf_counter()
    if angelo_bytes.startswith(ANGELO_MAGIC):
        if len(angelo_bytes) > max_bytes:
            raise ValueError(f"Raw .angelo archive exceeds safety limit ({max_bytes} bytes)")
        buf = angelo_bytes
    else:
        buf = decompress_zstd_bytes(angelo_bytes, max_bytes=max_bytes, max_ratio=max_ratio)

    min_len = 8 + _HEADER_SIZE + 32 + _NUM_SECTIONS * 8
    if len(buf) < min_len:
        raise ValueError("Truncated .angelo archive")
    pos = 0
    if buf[pos : pos + 8] != ANGELO_MAGIC:
        raise ValueError(f"Invalid .angelo magic: {buf[pos : pos + 8]!r}")
    pos += 8
    kind_id, endian_id, flags, header_len, n_blk, expected_raw_len = struct.unpack_from(_HEADER_FMT, buf, pos)
    pos += _HEADER_SIZE
    expected_sha = buf[pos : pos + 32]
    pos += 32

    if kind_id not in (0, 1, 2) or endian_id not in (0, 1):
        raise ValueError(f"Unsupported .angelo header kind={kind_id}, endian={endian_id}")
    if flags & ~FLAG_SHUFFLE8_METADATA:
        raise ValueError(f"Unsupported .angelo header flags: 0x{flags:x}")
    if header_len == 0 or header_len > MAX_HEADER_LEN:
        raise ValueError(f"Invalid embedded .blend header length: {header_len}")
    if n_blk > MAX_BLEND_BLOCKS:
        raise ValueError(f"Block count {n_blk} exceeds safety limit ({MAX_BLEND_BLOCKS})")
    if expected_raw_len > max_bytes:
        raise ValueError(f"Declared .blend size {expected_raw_len} exceeds safety limit ({max_bytes} bytes)")
    if pos + header_len + _NUM_SECTIONS * 8 > len(buf):
        raise ValueError("Truncated .angelo section directory")

    endian = "<" if endian_id == 0 else ">"
    header = buf[pos : pos + header_len]
    pos += header_len

    sec_lens = struct.unpack_from(f"<{_NUM_SECTIONS}Q", buf, pos)
    pos += 8 * _NUM_SECTIONS
    if pos + sum(sec_lens) != len(buf):
        raise ValueError(f"Corrupt .angelo section sizes: expected total {pos + sum(sec_lens)}, got {len(buf)}")

    secs: list[bytes] = []
    for sl in sec_lens:
        secs.append(buf[pos : pos + sl])
        pos += sl

    if (
        len(secs[0]) != n_blk * 4
        or len(secs[1]) != n_blk * 4
        or len(secs[2]) != n_blk * 8
        or len(secs[3]) != n_blk * 8
        or len(secs[4]) != n_blk * 8
        or len(secs[5]) != n_blk
        or len(secs[6]) != n_blk
    ):
        raise ValueError("Corrupt .angelo columnar BHead table lengths")

    use_shuf8 = bool(flags & FLAG_SHUFFLE8_METADATA)
    unshuf64 = _unshuffle8 if use_shuf8 else _unshuffle4

    codes = np.frombuffer(secs[0], dtype="<u4")
    sdna_nrs = np.frombuffer(_unshuffle4(secs[1]), dtype="<i4")
    old_ptr_deltas = np.frombuffer(unshuf64(secs[2]), dtype="<u8")
    old_ptrs = np.cumsum(old_ptr_deltas, dtype="<u8")
    lens = np.frombuffer(unshuf64(secs[3]), dtype="<i8")
    nrs = np.frombuffer(unshuf64(secs[4]), dtype="<i8")
    filter_ids = np.frombuffer(secs[5], dtype=np.uint8)
    buckets = np.frombuffer(secs[6], dtype=np.uint8)

    if use_shuf8:
        md_dw_ptr = _unshuffle8(secs[7]) if len(secs[7]) % 8 == 0 else secs[7]
    else:
        md_dw_ptr = _unshuffle4(secs[7]) if len(secs[7]) % 4 == 0 else secs[7]
    md_meta = _unshuffle4(secs[8]) if len(secs[8]) % 4 == 0 else secs[8]
    md_wnr = _unshuffle4(secs[9]) if len(secs[9]) % 4 == 0 else secs[9]
    md_ww = _unshuffle4(secs[10]) if len(secs[10]) % 4 == 0 else secs[10]
    s_other = secs[11]
    s_numeric = secs[12]
    s_images = secs[13]

    p_other = p_numeric = p_images = 0
    p_md_dw = p_md_meta = p_md_wnr = p_md_ww = 0

    bhead_sz = 32 if kind_id == 2 else (24 if kind_id == 1 else 20)
    out = bytearray()
    out.extend(header)

    last_ke_basis: dict[int, bytes] = {}
    current_ke_id = 0
    current_owner = b"HEAD"

    for i in range(n_blk):
        code_b = struct.pack("<I", int(codes[i]))
        sdna_nr = int(sdna_nrs[i])
        old_ptr = int(old_ptrs[i])
        length = int(lens[i])
        count = int(nrs[i])
        fid = int(filter_ids[i])
        bkt = int(buckets[i])
        if length < 0 or count < 0:
            raise ValueError(f"Corrupt negative block length/count ({length}, {count}) at block {i}")
        if len(out) + bhead_sz + length > expected_raw_len:
            raise ValueError(f"Decoded stream exceeds expected_raw_len ({expected_raw_len}) at block {i}")

        if code_b not in (b"DATA", b"ENDB"):
            current_owner = code_b
        owner = current_owner if code_b == b"DATA" else code_b

        if kind_id == 2:
            out.extend(struct.pack(endian + "4siQqq", code_b, sdna_nr, old_ptr, length, count))
        elif kind_id == 1:
            out.extend(struct.pack(endian + "4siQii", code_b, length, old_ptr, sdna_nr, count))
        else:
            out.extend(struct.pack(endian + "4siIii", code_b, length, old_ptr, sdna_nr, count))

        if code_b == b"KE\x00\x00":
            current_ke_id += 1
            last_ke_basis.pop(current_ke_id, None)

        if length == 0:
            continue

        if bkt == 3:  # MDeformVert
            if length % 16 != 0:
                raise ValueError(f"Corrupt MDeformVert length {length}")
            n_el = length // 16
            if p_md_dw + n_el * 8 > len(md_dw_ptr) or p_md_meta + n_el * 8 > len(md_meta):
                raise ValueError(f"Truncated MDeformVert stream at block {i}")
            dw_d = np.frombuffer(md_dw_ptr[p_md_dw : p_md_dw + n_el * 8], dtype="<u8")
            p_md_dw += n_el * 8
            dw = np.cumsum(dw_d, dtype="<u8")
            tot = np.frombuffer(md_meta[p_md_meta : p_md_meta + n_el * 4], dtype="<i4")
            p_md_meta += n_el * 4
            flg = np.frombuffer(md_meta[p_md_meta : p_md_meta + n_el * 4], dtype="<i4")
            p_md_meta += n_el * 4
            rec = np.empty(n_el, dtype=np.dtype([("dw", "<u8"), ("tot", "<i4"), ("flg", "<i4")]))
            rec["dw"] = dw
            rec["tot"] = tot
            rec["flg"] = flg
            out.extend(rec.tobytes())
            continue

        if bkt == 4:  # MDeformWeight
            if length % 8 != 0:
                raise ValueError(f"Corrupt MDeformWeight length {length}")
            n_el = length // 8
            if p_md_wnr + n_el * 4 > len(md_wnr) or p_md_ww + n_el * 4 > len(md_ww):
                raise ValueError(f"Truncated MDeformWeight stream at block {i}")
            dnr = np.frombuffer(md_wnr[p_md_wnr : p_md_wnr + n_el * 4], dtype="<i4")
            p_md_wnr += n_el * 4
            dw = np.frombuffer(md_ww[p_md_ww : p_md_ww + n_el * 4], dtype="<u4")
            p_md_ww += n_el * 4
            rec = np.empty(n_el, dtype=np.dtype([("nr", "<i4"), ("w", "<u4")]))
            rec["nr"] = dnr
            rec["w"] = dw
            out.extend(rec.tobytes())
            continue

        if bkt == 0:
            chunk = s_other[p_other : p_other + length]
            p_other += length
        elif bkt == 2:
            chunk = s_images[p_images : p_images + length]
            p_images += length
        elif bkt == 1:
            chunk = s_numeric[p_numeric : p_numeric + length]
            p_numeric += length
        else:
            raise ValueError(f"Unknown stream bucket {bkt}")

        if len(chunk) != length:
            raise ValueError(f"Truncated stream bucket {bkt} at block {i}")

        if fid == FILT_RAW:
            data = chunk
        elif fid == FILT_SHUFFLE2:
            if length % 2 != 0:
                raise ValueError(f"Invalid FILT_SHUFFLE2 length {length} at block {i}")
            data = _unshuffle2(chunk)
        elif fid == FILT_SHUFFLE4:
            if length % 4 != 0:
                raise ValueError(f"Invalid FILT_SHUFFLE4 length {length} at block {i}")
            data = _unshuffle4(chunk)
        elif fid == FILT_INT32_DELTA_SHUFFLE4:
            if length % 4 != 0:
                raise ValueError(f"Invalid FILT_INT32_DELTA_SHUFFLE4 length {length} at block {i}")
            data = _undelta_int32_unshuffle4(chunk)
        elif fid == FILT_F32_S2_DELTA_SHUFFLE4:
            if length % 8 != 0:
                raise ValueError(f"Invalid S2 length {length} at block {i}")
            data = _unstride_delta_unshuffle4(chunk, 2)
        elif fid == FILT_F32_S3_DELTA_SHUFFLE4:
            if length % 12 != 0:
                raise ValueError(f"Invalid S3 length {length} at block {i}")
            data = _unstride_delta_unshuffle4(chunk, 3)
        elif fid == FILT_F32_S4_DELTA_SHUFFLE4:
            if length % 16 != 0:
                raise ValueError(f"Invalid S4 length {length} at block {i}")
            data = _unstride_delta_unshuffle4(chunk, 4)
        elif fid == FILT_KE_XOR_SHUFFLE4:
            if current_ke_id not in last_ke_basis:
                raise ValueError(f"Shape-key XOR block without Basis key at block {i}")
            if length % 12 != 0 or len(last_ke_basis[current_ke_id]) != length:
                raise ValueError(f"Shape-key XOR length mismatch at block {i}")
            soa = _unshuffle4(chunk)
            n_v = length // 12
            xored = np.ascontiguousarray(np.frombuffer(soa, dtype="<u4").reshape(3, n_v).T).ravel()
            basis = np.frombuffer(last_ke_basis[current_ke_id], dtype="<u4")
            data = np.bitwise_xor(xored, basis).tobytes()
        else:
            raise ValueError(f"Unknown filter id {fid}")

        if code_b == b"DATA" and owner == b"KE\x00\x00" and sdna_nr == 0 and length >= 4096 and length % 12 == 0:
            if current_ke_id not in last_ke_basis:
                last_ke_basis[current_ke_id] = data
        out.extend(data)

    if (
        p_other != len(s_other)
        or p_numeric != len(s_numeric)
        or p_images != len(s_images)
        or p_md_dw != len(md_dw_ptr)
        or p_md_meta != len(md_meta)
        or p_md_wnr != len(md_wnr)
        or p_md_ww != len(md_ww)
    ):
        raise ValueError("Unconsumed trailing bytes in .angelo stream sections")

    restored = bytes(out)
    actual_sha = hashlib.sha256(restored).digest()
    if len(restored) != expected_raw_len:
        raise ValueError(f"Length mismatch on decode: expected {expected_raw_len}, got {len(restored)}")
    if verify_sha256 and actual_sha != expected_sha:
        raise ValueError(f"SHA-256 checksum mismatch: expected {expected_sha.hex()}, got {actual_sha.hex()}")

    kind_map = {0: "BHead4", 1: "SmallBHead8", 2: "LargeBHead8"}
    kind_name = kind_map[kind_id]
    try:
        _hsz, _hk, _en, file_ver = parse_blend_header(header)
        min_ver = min_blender_version_for_blend(kind_name, file_ver, zstd_compressed=True)
    except Exception:
        min_ver = "5.0" if kind_id == 2 else "3.0"

    meta = {
        "format": "blend",
        "angelo_bytes": len(angelo_bytes),
        "raw_blend_bytes": len(restored),
        "blocks_count": n_blk,
        "min_blender_version": min_ver,
        "sha256": actual_sha.hex(),
        "sha256_verified": bool(actual_sha == expected_sha),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }
    return restored, meta


def encode_angelo_file(
    src_blend: str | os.PathLike[str],
    dst_angelo: str | os.PathLike[str],
    *,
    zstd_level: int = 19,
    verify: bool = True,
    overwrite: bool = False,
) -> dict:
    """Encode an on-disk ``.blend`` file to ``.angelo`` atomically and optionally verify SHA-256."""
    src_p = Path(src_blend)
    dst_p = Path(dst_angelo)
    if src_p.is_symlink():
        raise ValueError(f"Refusing symlink input: {src_p}")
    if _paths_overlap(src_p, dst_p):
        raise ValueError(f"Output path cannot overwrite source file: {dst_p}")
    src_disk = src_p.stat().st_size
    raw, orig_enc = read_blend_raw_bytes(src_p)
    payload, meta = encode_angelo_bytes(raw, zstd_level=zstd_level)
    if verify:
        _restored, dec_meta = decode_angelo_bytes(payload, verify_sha256=True)
        if dec_meta["sha256"] != meta["sha256"]:
            raise RuntimeError("Post-encode SHA-256 verification failed")
        meta["sha256_verified"] = True
    else:
        meta["sha256_verified"] = False
    atomic_write_bytes(dst_p, payload, overwrite=overwrite)
    meta["source_path"] = str(src_p)
    meta["output_path"] = str(dst_p)
    meta["source_encoding"] = orig_enc
    meta["source_disk_bytes"] = src_disk
    meta["ratio_vs_source_disk"] = round(src_disk / max(1, len(payload)), 2)
    meta["content_lossy"] = False
    return meta


def decode_angelo_file(
    src_angelo: str | os.PathLike[str],
    dst_blend: str | os.PathLike[str],
    *,
    restore_zstd: str = "STOCK_SEEKABLE",
    verify_sha256: bool = True,
    overwrite: bool = False,
) -> dict:
    """Decode ``.angelo`` back into a stock-Blender-compatible ``.blend`` file atomically."""
    src_p = Path(src_angelo)
    dst_p = Path(dst_blend)
    if src_p.is_symlink():
        raise ValueError(f"Refusing symlink input: {src_p}")
    if _paths_overlap(src_p, dst_p):
        raise ValueError(f"Output path cannot overwrite source file: {dst_p}")
    angelo_bytes = src_p.read_bytes()
    raw_blend, meta = decode_angelo_bytes(angelo_bytes, verify_sha256=verify_sha256)
    mode = str(restore_zstd or "STOCK_SEEKABLE").upper()
    if mode == "NONE":
        out_bytes = raw_blend
    elif mode == "MAX":
        out_bytes = write_max_zstd_bytes(raw_blend, level=19)
    else:
        # Stock Blender seekable Zstd (1 MiB frames @ L3 for instant restore + seeking)
        out_bytes = write_seekable_zstd_bytes(raw_blend, frame_size=1024 * 1024, level=3)
    atomic_write_bytes(dst_p, out_bytes, overwrite=overwrite)
    meta["source_path"] = str(src_p)
    meta["output_path"] = str(dst_p)
    meta["restore_zstd"] = mode
    meta["output_disk_bytes"] = len(out_bytes)
    meta["content_lossy"] = False
    return meta


def verify_angelo_file(
    src_angelo: str | os.PathLike[str],
    *,
    strict_manifest: bool = False,
    file_checker=None,
) -> dict:
    """Verify a single ``.angelo`` file, ``ANGBDL01`` bundle, or concurrent ``.angelo`` directory."""
    src_p = Path(src_angelo)
    if src_p.is_symlink():
        raise ValueError(f"Refusing symlink input: {src_p}")
    if not src_p.exists():
        raise FileNotFoundError(f"Input path does not exist: {src_p}")
    if file_checker is not None:
        file_checker(src_p)
    if src_p.is_dir():
        return verify_angelo_directory(src_p, strict_manifest=strict_manifest, file_checker=file_checker)
    if is_angelo_bundle_file_fast(src_p):
        return verify_angelo_bundle_bytes(src_p.read_bytes(), source_path=str(src_p))
    angelo_bytes = src_p.read_bytes()
    _raw, meta = decode_angelo_bytes(angelo_bytes, verify_sha256=True)
    meta["source_path"] = str(src_p)
    meta["valid"] = True
    return meta


# ---------------------------------------------------------------------------
# Multi-Scene .angelo Bundle (ANGBDL01) & Concurrent .angelo Directory Support
# ---------------------------------------------------------------------------

_sanitize_rel_posix_path = sanitize_rel_posix_path
_resolve_contained_path = resolve_contained_path


def _to_angelo_rel_path(blend_rel_path: str) -> str:
    norm = sanitize_rel_posix_path(blend_rel_path)
    p = PurePosixPath(norm)
    if p.suffix.lower() == ".angelo":
        return norm
    if p.suffix.lower() == ".blend":
        return str(p.with_suffix(".angelo"))
    return norm + ".angelo"


def _to_blend_rel_path(rel_path: str) -> str:
    norm = sanitize_rel_posix_path(rel_path)
    p = PurePosixPath(norm)
    if p.suffix.lower() == ".blend":
        return norm
    if p.suffix.lower() == ".angelo":
        return str(p.with_suffix(".blend"))
    return norm + ".blend"


def _tag_member_role(rel_blend: str, *, is_main: bool = False) -> str:
    if is_main:
        return "main"
    p = PurePosixPath(rel_blend)
    dir_tokens = {seg.lower() for seg in p.parts[:-1]}
    stem_tokens = {tok for tok in re.split(r"[^a-z0-9]+", p.stem.lower()) if tok}
    all_tokens = dir_tokens | stem_tokens
    if all_tokens & _CONCURRENT_ROLE_TOKENS:
        return "concurrent_part"
    if all_tokens & _LIBRARY_ROLE_TOKENS:
        return "library"
    return "scene"


def _select_main_member(rel_paths: list[str], *, explicit_main: str = "", manifest_main: str = "") -> str:
    by_canon = {canonical_member_key(rp): rp for rp in rel_paths}
    if explicit_main:
        norm_explicit = _to_blend_rel_path(explicit_main)
        found = by_canon.get(canonical_member_key(norm_explicit))
        if found is None:
            raise ValueError(
                f"Specified main_member {explicit_main!r} not found in bundle members: {rel_paths[:12]}"
            )
        return found
    if manifest_main:
        try:
            norm_m = _to_blend_rel_path(manifest_main)
            found = by_canon.get(canonical_member_key(norm_m))
            if found is not None:
                return found
        except ValueError:
            pass
    # Prefer top-level scenes (depth 0) over nested folders such as assets/ or libraries/
    top_level = [rp for rp in rel_paths if "/" not in rp]
    pool = top_level or rel_paths
    for rp in pool:
        stem_tokens = {tok for tok in re.split(r"[^a-z0-9]+", PurePosixPath(rp).stem.lower()) if tok}
        if stem_tokens & _MAIN_NAME_TOKENS:
            return rp
    return pool[0]


def _swap_staged_directory(stage_dir: Path, out_root: Path, *, overwrite: bool) -> None:
    """Atomically swap ``stage_dir`` into ``out_root`` with backup rollback on failure."""
    if out_root.is_symlink() or getattr(out_root, "is_junction", lambda: False)():
        raise ValueError(f"Refusing symlink directory target: {out_root}")
    if out_root.exists() and not out_root.is_dir():
        raise ValueError(f"Output path exists as a file, not a directory: {out_root}")
    if not out_root.exists():
        os.replace(stage_dir, out_root)
        return
    has_contents = any(out_root.iterdir())
    if has_contents and not overwrite:
        raise FileExistsError(
            f"Output directory is not empty: {out_root}. Pass overwrite=True (or --force) to replace it."
        )
    backup_dir = out_root.parent / f".angelo_bak_{secrets.token_hex(6)}"
    os.replace(out_root, backup_dir)
    try:
        os.replace(stage_dir, out_root)
    except Exception:
        try:
            os.replace(backup_dir, out_root)
        except OSError:
            pass
        raise
    shutil.rmtree(backup_dir, ignore_errors=True)


def encode_angelo_bundle_entries(
    entries: list[dict],
    *,
    main_member: str = "",
    zstd_level: int = 19,
    verify: bool = True,
) -> tuple[bytes, dict]:
    """Pack multiple scenes into a single ``ANGBDL01`` ``.angelo`` bundle containing nested ``ANGELO01`` payloads."""
    t0 = time.perf_counter()
    if not entries:
        raise ValueError("Cannot create an empty .angelo bundle")
    if len(entries) > MAX_BUNDLE_MEMBERS:
        raise ValueError(f"Bundle member count exceeds limit ({MAX_BUNDLE_MEMBERS})")

    normalized_blends = [_to_blend_rel_path(str(item["rel_path"])) for item in entries]
    normalized_angelos = [_to_angelo_rel_path(rp) for rp in normalized_blends]
    check_member_path_collisions(normalized_blends)
    check_member_path_collisions(normalized_angelos)
    resolved_main = _select_main_member(normalized_blends, explicit_main=main_member)

    manifest_members: list[dict] = []
    blobs: list[bytes] = []
    total_raw = 0
    total_src_disk = 0

    for idx, item in enumerate(entries):
        rel_blend = normalized_blends[idx]
        rel_angelo = normalized_angelos[idx]
        role = str(item.get("role") or _tag_member_role(rel_blend, is_main=(rel_blend == resolved_main)))
        if rel_blend == resolved_main:
            role = "main"

        if item.get("angelo_bytes") is not None:
            ang_bytes = bytes(item["angelo_bytes"])
            raw_b, dec_m = decode_angelo_bytes(ang_bytes, verify_sha256=True)
            blend_sha = dec_m["sha256"]
            raw_len = len(raw_b)
            src_disk = int(item.get("source_disk_bytes", len(ang_bytes)))
            preset_applied = str(item.get("preset_applied") or "PASSTHROUGH")
        elif item.get("raw_blend") is not None:
            raw_b = bytes(item["raw_blend"])
            ang_bytes, enc_m = encode_angelo_bytes(raw_b, zstd_level=zstd_level)
            if verify:
                _r, dec_m = decode_angelo_bytes(ang_bytes, verify_sha256=True)
                if dec_m["sha256"] != enc_m["sha256"]:
                    raise RuntimeError(f"Nested SHA-256 verification failed for {rel_blend}")
            blend_sha = enc_m["sha256"]
            raw_len = len(raw_b)
            src_disk = int(item.get("source_disk_bytes", raw_len))
            preset_applied = str(item.get("preset_applied") or "RAW")
        else:
            sf = Path(item["source_file"])
            if sf.is_symlink():
                raise ValueError(f"Refusing symlink in .angelo bundle: {sf}")
            src_disk = sf.stat().st_size
            if is_angelo_bundle_file_fast(sf):
                raise ValueError(f"Cannot nest an ANGBDL01 bundle inside another bundle: {sf.name}")
            if is_angelo_single_file_fast(sf):
                ang_bytes = sf.read_bytes()
                raw_b, dec_m = decode_angelo_bytes(ang_bytes, verify_sha256=True)
                blend_sha = dec_m["sha256"]
                raw_len = len(raw_b)
                preset_applied = str(item.get("preset_applied") or "PASSTHROUGH")
            else:
                raw_b, _enc = read_blend_raw_bytes(sf)
                ang_bytes, enc_m = encode_angelo_bytes(raw_b, zstd_level=zstd_level)
                if verify:
                    _r, dec_m = decode_angelo_bytes(ang_bytes, verify_sha256=True)
                    if dec_m["sha256"] != enc_m["sha256"]:
                        raise RuntimeError(f"Nested SHA-256 verification failed for {rel_blend}")
                blend_sha = enc_m["sha256"]
                raw_len = len(raw_b)
                preset_applied = str(item.get("preset_applied") or "RAW")

        total_raw += raw_len
        total_src_disk += src_disk
        ang_sha = hashlib.sha256(ang_bytes).hexdigest()
        manifest_members.append({
            "rel_path": rel_blend,
            "angelo_rel_path": rel_angelo,
            "role": role,
            "raw_blend_bytes": raw_len,
            "angelo_bytes": len(ang_bytes),
            "blend_sha256": blend_sha,
            "angelo_sha256": ang_sha,
            "preset_applied": preset_applied,
        })
        blobs.append(ang_bytes)

    manifest = {
        "schema_version": 1,
        "format": "angelo_bundle",
        "main_member": resolved_main,
        "members": manifest_members,
    }
    manifest_bytes = json.dumps(manifest, separators=(",", ":"), sort_keys=True).encode("utf-8")
    if len(manifest_bytes) > MAX_MANIFEST_BYTES:
        raise ValueError("Generated bundle manifest exceeds safety limit")

    out = io.BytesIO()
    out.write(ANGELO_BUNDLE_MAGIC)
    out.write(struct.pack("<I", len(manifest_bytes)))
    out.write(manifest_bytes)
    for blob in blobs:
        out.write(blob)

    bundle_bytes = out.getvalue()
    meta = {
        "format": "angelo_bundle",
        "magic": ANGELO_BUNDLE_MAGIC.decode("ascii"),
        "main_member": resolved_main,
        "member_count": len(manifest_members),
        "raw_blend_bytes": total_raw,
        "source_disk_bytes": total_src_disk,
        "angelo_bytes": len(bundle_bytes),
        "ratio_vs_raw": round(total_raw / max(1, len(bundle_bytes)), 2),
        "ratio_vs_source_disk": round(total_src_disk / max(1, len(bundle_bytes)), 2),
        "sha256_verified": bool(verify),
        "members": manifest_members,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }
    return bundle_bytes, meta


def _parse_angelo_bundle_blobs(bundle_bytes: bytes) -> tuple[dict, list[tuple[dict, bytes]]]:
    if len(bundle_bytes) < 12 or bundle_bytes[:8] != ANGELO_BUNDLE_MAGIC:
        raise ValueError(f"Invalid .angelo bundle magic: {bundle_bytes[:8]!r}")
    manifest_len = struct.unpack_from("<I", bundle_bytes, 8)[0]
    if manifest_len == 0 or manifest_len > MAX_MANIFEST_BYTES or 12 + manifest_len > len(bundle_bytes):
        raise ValueError("Corrupt .angelo bundle manifest length")
    manifest = json.loads(bundle_bytes[12 : 12 + manifest_len].decode("utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Corrupt .angelo bundle manifest root")
    members = manifest.get("members")
    if not isinstance(members, list) or len(members) == 0:
        raise ValueError("Empty or invalid .angelo bundle member list")
    if len(members) > MAX_BUNDLE_MEMBERS:
        raise ValueError(f"Bundle member count exceeds limit ({MAX_BUNDLE_MEMBERS})")

    # Validate all paths & collisions upfront before decoding or writing anything
    rel_blends: list[str] = []
    rel_angelos: list[str] = []
    for m in members:
        if not isinstance(m, dict):
            raise ValueError("Corrupt .angelo bundle member entry")
        rb = _to_blend_rel_path(str(m.get("rel_path") or ""))
        ra = _to_angelo_rel_path(str(m.get("angelo_rel_path") or rb))
        rel_blends.append(rb)
        rel_angelos.append(ra)
    check_member_path_collisions(rel_blends)
    check_member_path_collisions(rel_angelos)

    pos = 12 + manifest_len
    out: list[tuple[dict, bytes]] = []
    for idx, m in enumerate(members):
        sz = int(m.get("angelo_bytes", -1))
        if sz <= 0 or pos + sz > len(bundle_bytes):
            raise ValueError(f"Truncated .angelo bundle member {rel_blends[idx]!r}")
        blob = bundle_bytes[pos : pos + sz]
        pos += sz
        expected_ang_sha = validate_sha256_hex(m.get("angelo_sha256"), label="angelo_sha256")
        expected_blend_sha = validate_sha256_hex(m.get("blend_sha256"), label="blend_sha256")
        if hashlib.sha256(blob).hexdigest() != expected_ang_sha:
            raise ValueError(f"Bundle member payload SHA-256 mismatch for {rel_blends[idx]!r}")
        clean_m = {
            "rel_path": rel_blends[idx],
            "angelo_rel_path": rel_angelos[idx],
            "role": str(m.get("role") or "scene"),
            "raw_blend_bytes": int(m.get("raw_blend_bytes", 0)),
            "angelo_bytes": sz,
            "blend_sha256": expected_blend_sha,
            "angelo_sha256": expected_ang_sha,
        }
        out.append((clean_m, blob))
    if pos != len(bundle_bytes):
        raise ValueError(f"Trailing bytes in .angelo bundle: expected {pos}, got {len(bundle_bytes)}")
    clean_main = str(manifest.get("main_member") or rel_blends[0])
    clean_main = _select_main_member(rel_blends, manifest_main=clean_main)
    return {"schema_version": int(manifest.get("schema_version", 1)), "main_member": clean_main}, out


def verify_angelo_bundle_bytes(bundle_bytes: bytes, *, source_path: str = "") -> dict:
    """Verify every nested ``ANGELO01`` member inside an ``ANGBDL01`` bundle bit-for-bit."""
    t0 = time.perf_counter()
    manifest, pairs = _parse_angelo_bundle_blobs(bundle_bytes)
    verified = []
    total_raw = 0
    for m, blob in pairs:
        raw_b, dec_m = decode_angelo_bytes(blob, verify_sha256=True)
        if dec_m["sha256"] != m["blend_sha256"]:
            raise ValueError(f"Nested .blend SHA-256 mismatch for {m['rel_path']!r}")
        total_raw += len(raw_b)
        verified.append({
            "rel_path": m["rel_path"],
            "role": m["role"],
            "raw_blend_bytes": len(raw_b),
            "angelo_bytes": len(blob),
            "sha256": dec_m["sha256"],
        })
    return {
        "format": "angelo_bundle",
        "source_path": source_path,
        "main_member": manifest["main_member"],
        "member_count": len(verified),
        "angelo_bytes": len(bundle_bytes),
        "raw_blend_bytes": total_raw,
        "valid": True,
        "sha256_verified": True,
        "members": verified,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


def _scan_directory_scenes(
    src_dir: Path,
    *,
    main_member: str = "",
    exclude_paths: tuple[Path, ...] = (),
    file_checker=None,
) -> tuple[list[dict], dict]:
    """Scan a project or live concurrent ``.angelo`` directory, handling pairs, bundles, companions & drift."""
    src_root = src_dir.resolve()
    excl_res = set()
    for ep in exclude_paths:
        try:
            excl_res.add(Path(ep).resolve())
        except OSError:
            pass

    # Load optional angelo_bundle.json as 'last_packed' metadata (never blocks live edits or new files!)
    last_manifest: dict = {}
    last_by_canon: dict[str, dict] = {}
    manifest_file = src_root / ANGELO_BUNDLE_MANIFEST
    if manifest_file.is_file() and not manifest_file.is_symlink():
        if file_checker is not None:
            file_checker(manifest_file)
        if manifest_file.stat().st_size <= MAX_MANIFEST_BYTES:
            parsed = json.loads(manifest_file.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                last_manifest = parsed
                for m in parsed.get("members") or ():
                    if isinstance(m, dict) and m.get("rel_path"):
                        try:
                            rb = _to_blend_rel_path(str(m["rel_path"]))
                            last_by_canon[canonical_member_key(rb)] = m
                        except ValueError:
                            pass

    # Group files by canonical blend-stem so foo.blend + foo.angelo pairs resolve cleanly by mtime.
    by_canon: dict[str, list[tuple[str, Path]]] = {}
    skipped_bundles: list[str] = []
    companion_assets: list[str] = []

    for f in sorted(src_root.rglob("*")):
        if f.is_symlink() or not f.is_file():
            continue
        rel_parts = f.relative_to(src_root).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        if f.name == ANGELO_BUNDLE_MANIFEST and len(rel_parts) == 1:
            continue
        try:
            f_res = f.resolve()
        except OSError:
            continue
        if f_res in excl_res:
            continue
        ext = f.suffix.lower()
        rel_posix = f.relative_to(src_root).as_posix()
        if ext in (".blend", ".angelo"):
            if file_checker is not None:
                file_checker(f)
            if ext == ".angelo" and is_angelo_bundle_file_fast(f):
                skipped_bundles.append(rel_posix)
                continue
            rel_blend = _to_blend_rel_path(rel_posix)
            ckey = canonical_member_key(rel_blend)
            by_canon.setdefault(ckey, []).append((rel_blend, f))
        elif ext in _COMPANION_ASSET_EXTS:
            companion_assets.append(rel_posix)

    if not by_canon:
        raise ValueError(f"No .blend or single-scene .angelo files found in directory: {src_dir}")

    chosen: list[tuple[str, Path]] = []
    pair_resolutions: list[dict] = []
    for ckey in sorted(by_canon.keys()):
        group = by_canon[ckey]
        if len(group) == 1:
            chosen.append(group[0])
            continue
        # Only resolve .blend + .angelo pair for the exact same stem; reject distinct case/Unicode collisions!
        exts = {f.suffix.lower() for _, f in group}
        if len(group) == 2 and exts == {".blend", ".angelo"}:
            # Prefer newer mtime (tie-break: .angelo)
            ranked = sorted(
                group,
                key=lambda item: (item[1].stat().st_mtime_ns, 1 if item[1].suffix.lower() == ".angelo" else 0),
                reverse=True,
            )
            win_rel, win_path = ranked[0]
            lose_path = ranked[1][1]
            chosen.append((win_rel, win_path))
            pair_resolutions.append({
                "rel_path": win_rel,
                "chosen": win_path.relative_to(src_root).as_posix(),
                "skipped": lose_path.relative_to(src_root).as_posix(),
                "reason": "newer_mtime",
            })
        else:
            names = [f.relative_to(src_root).as_posix() for _, f in group]
            raise ValueError(f"Case/Unicode colliding scene files in folder: {names}")

    rel_paths = [rp for rp, _ in chosen]
    check_member_path_collisions(rel_paths)
    resolved_main = _select_main_member(
        rel_paths,
        explicit_main=main_member,
        manifest_main=str(last_manifest.get("main_member") or ""),
    )

    entries: list[dict] = []
    added_since_pack: list[str] = []
    modified_since_pack: list[str] = []
    unchanged_since_pack: list[str] = []

    for rel_blend, f in chosen:
        ckey = canonical_member_key(rel_blend)
        prev_m = last_by_canon.get(ckey)
        role = str(prev_m.get("role")) if (prev_m and prev_m.get("role")) else _tag_member_role(
            rel_blend, is_main=(rel_blend == resolved_main)
        )
        if rel_blend == resolved_main:
            role = "main"
        entries.append({"rel_path": rel_blend, "role": role, "source_file": f})
        if last_manifest:
            if prev_m is None:
                added_since_pack.append(rel_blend)
            else:
                cur_sha = hashlib.sha256(f.read_bytes()).hexdigest()
                if f.suffix.lower() == ".angelo" and cur_sha == str(prev_m.get("angelo_sha256") or ""):
                    unchanged_since_pack.append(rel_blend)
                else:
                    modified_since_pack.append(rel_blend)

    missing_since_pack = (
        [str(m.get("rel_path")) for ckey, m in last_by_canon.items() if ckey not in by_canon]
        if last_manifest
        else []
    )

    scan_info = {
        "main_member": resolved_main,
        "skipped_bundles": skipped_bundles,
        "pair_resolutions": pair_resolutions,
        "excluded_companion_assets": companion_assets[:64],
        "excluded_companion_count": len(companion_assets),
        "had_manifest": bool(last_manifest),
        "added_since_pack": added_since_pack,
        "modified_since_pack": modified_since_pack,
        "unchanged_since_pack": unchanged_since_pack,
        "missing_since_pack": missing_since_pack,
    }
    return entries, scan_info


def _collect_directory_scene_entries(
    src_dir: Path,
    *,
    main_member: str = "",
    exclude_paths: tuple[Path, ...] = (),
    file_checker=None,
) -> list[dict]:
    """Collect non-symlink .blend and single-scene .angelo files from a project or concurrent-edit folder."""
    entries, _info = _scan_directory_scenes(
        src_dir, main_member=main_member, exclude_paths=exclude_paths, file_checker=file_checker
    )
    return entries


def encode_angelo_directory(
    entries: list[dict],
    dst_dir: str | os.PathLike[str],
    *,
    main_member: str = "",
    zstd_level: int = 19,
    verify: bool = True,
    overwrite: bool = False,
) -> dict:
    """Atomically write a concurrent-edit ``.angelo`` workspace directory with independent nested ``.angelo`` files."""
    t0 = time.perf_counter()
    if not entries:
        raise ValueError("Cannot create an empty .angelo workspace directory")
    if len(entries) > MAX_BUNDLE_MEMBERS:
        raise ValueError(f"Directory member count exceeds limit ({MAX_BUNDLE_MEMBERS})")

    out_root = Path(dst_dir)
    if out_root.is_symlink() or getattr(out_root, "is_junction", lambda: False)():
        raise ValueError(f"Refusing symlink directory target: {out_root}")
    if out_root.exists():
        if not out_root.is_dir():
            raise ValueError(f"Output path exists as a file, not a directory: {out_root}")
        if not overwrite and any(out_root.iterdir()):
            raise FileExistsError(
                f"Output directory already exists and is not empty: {out_root}. "
                "Pass overwrite=True (or --force) to replace it."
            )

    normalized_blends = [_to_blend_rel_path(str(item["rel_path"])) for item in entries]
    normalized_angelos = [_to_angelo_rel_path(rp) for rp in normalized_blends]
    check_member_path_collisions(normalized_blends)
    check_member_path_collisions(normalized_angelos)
    resolved_main = _select_main_member(normalized_blends, explicit_main=main_member)

    out_root.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = out_root.parent / f".angelo_stage_{secrets.token_hex(6)}"
    stage_dir.mkdir(parents=True, exist_ok=False)

    manifest_members: list[dict] = []
    total_raw = 0
    total_ang = 0
    total_src_disk = 0

    try:
        for idx, item in enumerate(entries):
            rel_blend = normalized_blends[idx]
            rel_angelo = normalized_angelos[idx]
            role = str(item.get("role") or _tag_member_role(rel_blend, is_main=(rel_blend == resolved_main)))
            if rel_blend == resolved_main:
                role = "main"
            dst_file = resolve_contained_path(stage_dir, rel_angelo)

            if item.get("angelo_bytes") is not None:
                ang_bytes = bytes(item["angelo_bytes"])
                raw_b, dec_m = decode_angelo_bytes(ang_bytes, verify_sha256=True)
                blend_sha = dec_m["sha256"]
                raw_len = len(raw_b)
                src_disk = int(item.get("source_disk_bytes", len(ang_bytes)))
                preset_applied = str(item.get("preset_applied") or "PASSTHROUGH")
            elif item.get("raw_blend") is not None:
                raw_b = bytes(item["raw_blend"])
                ang_bytes, enc_m = encode_angelo_bytes(raw_b, zstd_level=zstd_level)
                if verify:
                    _r, dec_m = decode_angelo_bytes(ang_bytes, verify_sha256=True)
                    if dec_m["sha256"] != enc_m["sha256"]:
                        raise RuntimeError(f"SHA-256 verification failed for {rel_blend}")
                blend_sha = enc_m["sha256"]
                raw_len = len(raw_b)
                src_disk = int(item.get("source_disk_bytes", raw_len))
                preset_applied = str(item.get("preset_applied") or "RAW")
            else:
                sf = Path(item["source_file"])
                if sf.is_symlink():
                    raise ValueError(f"Refusing symlink in .angelo workspace: {sf}")
                src_disk = sf.stat().st_size
                if is_angelo_bundle_file_fast(sf):
                    raise ValueError(f"Cannot nest an ANGBDL01 bundle inside a workspace dir: {sf.name}")
                if is_angelo_single_file_fast(sf):
                    ang_bytes = sf.read_bytes()
                    raw_b, dec_m = decode_angelo_bytes(ang_bytes, verify_sha256=True)
                    blend_sha = dec_m["sha256"]
                    raw_len = len(raw_b)
                    preset_applied = str(item.get("preset_applied") or "PASSTHROUGH")
                else:
                    raw_b, _enc = read_blend_raw_bytes(sf)
                    ang_bytes, enc_m = encode_angelo_bytes(raw_b, zstd_level=zstd_level)
                    if verify:
                        _r, dec_m = decode_angelo_bytes(ang_bytes, verify_sha256=True)
                        if dec_m["sha256"] != enc_m["sha256"]:
                            raise RuntimeError(f"SHA-256 verification failed for {rel_blend}")
                    blend_sha = enc_m["sha256"]
                    raw_len = len(raw_b)
                    preset_applied = str(item.get("preset_applied") or "RAW")

            atomic_write_bytes(dst_file, ang_bytes, overwrite=True)
            total_raw += raw_len
            total_ang += len(ang_bytes)
            total_src_disk += src_disk
            manifest_members.append({
                "rel_path": rel_blend,
                "angelo_rel_path": rel_angelo,
                "role": role,
                "raw_blend_bytes": raw_len,
                "angelo_bytes": len(ang_bytes),
                "blend_sha256": blend_sha,
                "angelo_sha256": hashlib.sha256(ang_bytes).hexdigest(),
                "preset_applied": preset_applied,
            })

        manifest = {
            "schema_version": 1,
            "format": "angelo_directory",
            "main_member": resolved_main,
            "members": manifest_members,
        }
        manifest_bytes = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8")
        atomic_write_bytes(stage_dir / ANGELO_BUNDLE_MANIFEST, manifest_bytes, overwrite=True)
        _swap_staged_directory(stage_dir, out_root, overwrite=overwrite)
    except Exception:
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise

    total_disk = total_ang + len(manifest_bytes)
    return {
        "format": "angelo_directory",
        "output_path": str(out_root),
        "main_member": resolved_main,
        "member_count": len(manifest_members),
        "raw_blend_bytes": total_raw,
        "source_disk_bytes": total_src_disk,
        "angelo_bytes": total_disk,
        "ratio_vs_raw": round(total_raw / max(1, total_disk), 2),
        "ratio_vs_source_disk": round(total_src_disk / max(1, total_disk), 2),
        "sha256_verified": bool(verify),
        "members": manifest_members,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


def verify_angelo_directory(
    src_dir: str | os.PathLike[str],
    *,
    strict_manifest: bool = False,
    file_checker=None,
) -> dict:
    """Verify every nested ``.angelo`` file inside a concurrent ``.angelo`` workspace directory.

    Each nested ``ANGELO01`` scene is verified against its own embedded SHA-256 checksum.
    The workspace ``angelo_bundle.json`` hashes are treated as last-packed metadata so live
    concurrent edits report drift cleanly instead of bricking verification (unless ``strict_manifest=True``).
    """
    t0 = time.perf_counter()
    root = Path(src_dir)
    manifest_file = root / ANGELO_BUNDLE_MANIFEST
    if not manifest_file.is_file() or manifest_file.is_symlink():
        raise ValueError(f"Missing {ANGELO_BUNDLE_MANIFEST} in .angelo directory: {root}")
    if file_checker is not None:
        file_checker(manifest_file)
    if manifest_file.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError(f"{ANGELO_BUNDLE_MANIFEST} exceeds safety limit")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Corrupt angelo_bundle.json")
    manifest_members = manifest.get("members") or []
    if not isinstance(manifest_members, list) or len(manifest_members) > MAX_BUNDLE_MEMBERS:
        raise ValueError("Corrupt angelo_bundle.json member list")

    last_by_canon: dict[str, dict] = {}
    for m in manifest_members:
        if isinstance(m, dict):
            ang_rel = sanitize_rel_posix_path(str(m.get("angelo_rel_path") or ""))
            last_by_canon[canonical_member_key(ang_rel)] = m

    # Scan live .angelo files on disk so added or edited members are verified too
    disk_files: list[tuple[str, Path]] = []
    for f in sorted(root.rglob("*.angelo")):
        if f.is_symlink() or not f.is_file():
            continue
        rel_parts = f.relative_to(root).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        if file_checker is not None:
            file_checker(f)
        if is_angelo_bundle_file_fast(f):
            continue
        disk_files.append((sanitize_rel_posix_path(f.relative_to(root).as_posix()), f))

    if not disk_files:
        raise ValueError(f"No .angelo scene files found in workspace directory: {root}")
    check_member_path_collisions([rp for rp, _ in disk_files])

    verified = []
    modified_since_pack: list[str] = []
    added_since_pack: list[str] = []
    seen_disk_keys: set[str] = set()
    total_raw = 0
    total_ang = 0

    for ang_rel, ang_path in disk_files:
        ckey = canonical_member_key(ang_rel)
        seen_disk_keys.add(ckey)
        blob = ang_path.read_bytes()
        blob_sha = hashlib.sha256(blob).hexdigest()
        raw_b, dec_m = decode_angelo_bytes(blob, verify_sha256=True)

        prev_m = last_by_canon.get(ckey)
        rel_blend = _to_blend_rel_path(str(prev_m["rel_path"])) if (prev_m and prev_m.get("rel_path")) else _to_blend_rel_path(ang_rel)
        status = "unchanged"
        if prev_m is None:
            status = "added_since_pack"
            added_since_pack.append(ang_rel)
            if strict_manifest:
                raise ValueError(f"Unlisted .angelo member added since last pack: {ang_rel}")
        else:
            expected_ang_sha = str(prev_m.get("angelo_sha256") or "")
            expected_blend_sha = str(prev_m.get("blend_sha256") or "")
            if (expected_ang_sha and blob_sha != expected_ang_sha) or (
                expected_blend_sha and dec_m["sha256"] != expected_blend_sha
            ):
                status = "modified_since_pack"
                modified_since_pack.append(ang_rel)
                if strict_manifest:
                    raise ValueError(f"Member SHA-256 differs from last-packed manifest for {ang_rel}")

        total_raw += len(raw_b)
        total_ang += len(blob)
        verified.append({
            "rel_path": rel_blend,
            "angelo_rel_path": ang_rel,
            "role": str(prev_m.get("role") if prev_m else _tag_member_role(rel_blend)),
            "raw_blend_bytes": len(raw_b),
            "angelo_bytes": len(blob),
            "sha256": dec_m["sha256"],
            "workspace_status": status,
        })

    missing_from_pack = [
        str(m.get("angelo_rel_path"))
        for ckey, m in last_by_canon.items()
        if ckey not in seen_disk_keys
    ]
    if strict_manifest and missing_from_pack:
        raise ValueError(f"Missing .angelo workspace member(s): {missing_from_pack}")

    in_sync = not (modified_since_pack or added_since_pack or missing_from_pack)
    return {
        "format": "angelo_directory",
        "source_path": str(root),
        "main_member": str(manifest.get("main_member") or ""),
        "member_count": len(verified),
        "angelo_bytes": total_ang,
        "raw_blend_bytes": total_raw,
        "valid": True,
        "sha256_verified": True,
        "manifest_in_sync": in_sync,
        "modified_since_pack": modified_since_pack,
        "added_since_pack": added_since_pack,
        "missing_from_pack": missing_from_pack,
        "members": verified,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


def encode_angelo_bundle_from_dir(
    src_dir: str | os.PathLike[str],
    dst_path: str | os.PathLike[str],
    *,
    bundle_mode: str = "BUNDLE",
    main_member: str = "",
    zstd_level: int = 19,
    verify: bool = True,
    overwrite: bool = False,
    file_checker=None,
) -> dict:
    """Encode a folder of multiple ``.blend``/``.angelo`` files into a single ``ANGBDL01`` bundle or concurrent ``.angelo`` directory."""
    src_root = Path(src_dir)
    dst_p = Path(dst_path)
    if src_root.is_symlink():
        raise ValueError(f"Refusing symlink directory input: {src_root}")
    if _paths_overlap(src_root, dst_p):
        raise ValueError(f"Output path cannot overwrite or reside inside source directory: {dst_p}")

    entries, scan_info = _scan_directory_scenes(
        src_root, main_member=main_member, exclude_paths=(dst_p,), file_checker=file_checker
    )
    resolved_main = scan_info["main_member"]
    if str(bundle_mode).upper() == "DIRECTORY":
        res = encode_angelo_directory(
            entries,
            dst_p,
            main_member=resolved_main,
            zstd_level=zstd_level,
            verify=verify,
            overwrite=overwrite,
        )
        res["source_path"] = str(src_root)
    else:
        payload, res = encode_angelo_bundle_entries(
            entries, main_member=resolved_main, zstd_level=zstd_level, verify=verify
        )
        atomic_write_bytes(dst_p, payload, overwrite=overwrite)
        res["source_path"] = str(src_root)
        res["output_path"] = str(dst_p)

    res["content_lossy"] = False
    if scan_info["excluded_companion_count"] > 0:
        res["excluded_companion_count"] = scan_info["excluded_companion_count"]
        res["excluded_companion_assets"] = scan_info["excluded_companion_assets"]
    if scan_info["skipped_bundles"]:
        res["skipped_nested_bundles"] = scan_info["skipped_bundles"]
    if scan_info["pair_resolutions"]:
        res["pair_resolutions"] = scan_info["pair_resolutions"]
    if scan_info["had_manifest"]:
        res["workspace_sync"] = {
            "added": scan_info["added_since_pack"],
            "modified": scan_info["modified_since_pack"],
            "unchanged": scan_info["unchanged_since_pack"],
            "missing": scan_info["missing_since_pack"],
        }
    return res


def decode_angelo_bundle(
    src_path: str | os.PathLike[str],
    dst_dir: str | os.PathLike[str],
    *,
    unpack_mode: str = "BLEND",
    restore_zstd: str = "STOCK_SEEKABLE",
    verify_sha256: bool = True,
    overwrite: bool = False,
    file_checker=None,
) -> dict:
    """Atomically unpack an ``ANGBDL01`` bundle or concurrent ``.angelo`` workspace into stock ``.blend`` files or an ``.angelo`` dir."""
    t0 = time.perf_counter()
    src_p = Path(src_path)
    out_root = Path(dst_dir)
    if src_p.is_symlink():
        raise ValueError(f"Refusing symlink input: {src_p}")
    if _paths_overlap(src_p, out_root):
        raise ValueError(f"Output directory cannot overwrite or reside inside source: {out_root}")
    if out_root.is_symlink() or getattr(out_root, "is_junction", lambda: False)():
        raise ValueError(f"Refusing symlink directory target: {out_root}")
    if out_root.exists():
        if not out_root.is_dir():
            raise ValueError(f"Output path exists as a file, not a directory: {out_root}")
        if not overwrite and any(out_root.iterdir()):
            raise FileExistsError(
                f"Output directory already exists and is not empty: {out_root}. "
                "Pass overwrite=True (or --force) to replace it."
            )

    from_dir = src_p.is_dir()
    if from_dir:
        entries, scan_info = _scan_directory_scenes(src_p, file_checker=file_checker)
        main_member = scan_info["main_member"]
        pairs: list[tuple[dict, bytes]] = []
        for ent in entries:
            sf = Path(ent["source_file"])
            if is_angelo_single_file_fast(sf):
                blob = sf.read_bytes()
            else:
                raw_b, _enc = read_blend_raw_bytes(sf)
                blob, _em = encode_angelo_bytes(raw_b, zstd_level=3)
            pairs.append((
                {
                    "rel_path": ent["rel_path"],
                    "angelo_rel_path": _to_angelo_rel_path(ent["rel_path"]),
                    "role": ent["role"],
                    "blend_sha256": "",  # Verified via nested ANGELO01 embedded SHA-256
                },
                blob,
            ))
    else:
        if file_checker is not None:
            file_checker(src_p)
        manifest, pairs = _parse_angelo_bundle_blobs(src_p.read_bytes())
        main_member = manifest["main_member"]

    mode_u = str(unpack_mode or "BLEND").upper()
    z_mode = str(restore_zstd or "STOCK_SEEKABLE").upper()

    # Validate collision-free destination paths upfront
    target_rels = [
        _to_angelo_rel_path(m["rel_path"]) if mode_u == "ANGELO_DIR" else _to_blend_rel_path(m["rel_path"])
        for m, _ in pairs
    ]
    check_member_path_collisions(target_rels)

    out_root.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = out_root.parent / f".angelo_unpack_{secrets.token_hex(6)}"
    stage_dir.mkdir(parents=True, exist_ok=False)

    unpacked: list[dict] = []
    dir_manifest_members: list[dict] = []
    main_rel_out = ""
    total_out_bytes = 0

    try:
        for m, blob in pairs:
            rel_blend = _to_blend_rel_path(str(m["rel_path"]))
            rel_angelo = _to_angelo_rel_path(rel_blend)
            raw_blend, dec_m = decode_angelo_bytes(blob, verify_sha256=verify_sha256)
            expected_blend_sha = str(m.get("blend_sha256") or "")
            if verify_sha256 and expected_blend_sha and dec_m["sha256"] != expected_blend_sha:
                raise ValueError(f"Nested .blend SHA-256 mismatch for {rel_blend}")

            if mode_u == "ANGELO_DIR":
                dst_rel = rel_angelo
                dst_file = resolve_contained_path(stage_dir, dst_rel)
                atomic_write_bytes(dst_file, blob, overwrite=True)
                written_bytes = len(blob)
            else:
                dst_rel = rel_blend
                dst_file = resolve_contained_path(stage_dir, dst_rel)
                if z_mode == "NONE":
                    out_bytes = raw_blend
                elif z_mode == "MAX":
                    out_bytes = write_max_zstd_bytes(raw_blend, level=19)
                else:
                    out_bytes = write_seekable_zstd_bytes(raw_blend, frame_size=1024 * 1024, level=3)
                atomic_write_bytes(dst_file, out_bytes, overwrite=True)
                written_bytes = len(out_bytes)

            total_out_bytes += written_bytes
            if rel_blend == main_member or not main_rel_out:
                main_rel_out = dst_rel

            dir_manifest_members.append({
                "rel_path": rel_blend,
                "angelo_rel_path": rel_angelo,
                "role": str(m.get("role") or "scene"),
                "raw_blend_bytes": len(raw_blend),
                "angelo_bytes": len(blob),
                "blend_sha256": dec_m["sha256"],
                "angelo_sha256": hashlib.sha256(blob).hexdigest(),
            })
            unpacked.append({
                "rel_path": dst_rel,
                "role": str(m.get("role") or "scene"),
                "output_path": str(out_root / Path(*dst_rel.split("/"))),
                "output_bytes": written_bytes,
                "sha256": dec_m["sha256"],
            })

        if mode_u == "ANGELO_DIR":
            # Write sanitized manifest built strictly from verified member metadata
            dir_manifest = {
                "schema_version": 1,
                "format": "angelo_directory",
                "main_member": main_member,
                "members": dir_manifest_members,
            }
            atomic_write_bytes(
                stage_dir / ANGELO_BUNDLE_MANIFEST,
                json.dumps(dir_manifest, indent=2, sort_keys=True).encode("utf-8"),
                overwrite=True,
            )

        _swap_staged_directory(stage_dir, out_root, overwrite=overwrite)
    except Exception:
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise

    main_output_path = str(out_root / Path(*main_rel_out.split("/"))) if main_rel_out else ""
    return {
        "format": "angelo_directory" if mode_u == "ANGELO_DIR" else "blend_directory",
        "source_path": str(src_p),
        "output_path": str(out_root),
        "main_output_path": main_output_path,
        "main_member": main_member,
        "member_count": len(unpacked),
        "output_disk_bytes": total_out_bytes,
        "sha256_verified": bool(verify_sha256),
        "content_lossy": False,
        "members": unpacked,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }
