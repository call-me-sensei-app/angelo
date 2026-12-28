# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python binary .blend & .angelo analyzer (NO_NUMPY_OK, cross-platform macOS/Windows/Linux).

Parses Blender 3.x/4.x (12-byte header, BHead4/SmallBHead8) and Blender 5.x (17-byte header,
LargeBHead8) plus the SDNA table, as well as Angelo ``.angelo`` (``ANGELO01`` / ``ANGBDL01``)
archive headers and concurrent workspace directories.
Uses Python stdlib + Blender's bundled ``zstandard`` module (zero external CLI binaries).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import gzip
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import struct
import unicodedata
import zlib

ANGELO_MAGIC = b"ANGELO01"
ANGELO_BUNDLE_MAGIC = b"ANGBDL01"
ANGELO_BUNDLE_MANIFEST = "angelo_bundle.json"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
ZSTD_MAGIC_U32 = 0xFD2FB528
ZSTD_SKIPPABLE_MIN = 0x184D2A50
ZSTD_SKIPPABLE_MAX = 0x184D2A5F

MAX_BLEND_BLOCKS = 20_000_000
MAX_HEADER_LEN = 64
MAX_BUNDLE_MEMBERS = 4096
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_SDNA_ENTRIES = 1_000_000
DEFAULT_MAX_DECOMPRESS_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB hard ceiling
DEFAULT_MAX_DECOMPRESS_RATIO = 512
_DECOMPRESS_FLOOR_BYTES = 64 * 1024 * 1024  # 64 MiB floor for valid small high-ratio scenes

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_WIN32_RESERVED_STEMS = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{i}" for i in range(10)}
    | {f"LPT{i}" for i in range(10)}
)

_ID_NON_ASSET_CODES = frozenset({
    b"DATA", b"ENDB", b"GLOB", b"REND", b"TEST", b"DNA1",
    b"WM\x00\x00", b"SN\x00\x00", b"WS\x00\x00", b"BR\x00\x00",
})


@dataclass
class BlendBlock:
    code: bytes
    sdna_nr: int
    old_ptr: int
    length: int
    count: int
    bhead_offset: int
    bhead_size: int
    data_offset: int
    data: bytes
    owner_code: bytes


@dataclass
class SDNAInfo:
    names: list[str]
    types: list[str]
    type_lens: list[int]
    structs: list[tuple[str, list[tuple[str, str]]]]


# ---------------------------------------------------------------------------
# Cross-Platform Path & Manifest Safety Helpers (macOS / Windows / Linux)
# ---------------------------------------------------------------------------

def validate_sha256_hex(value: object, *, label: str = "sha256") -> str:
    """Validate a mandatory 64-character lowercase hexadecimal SHA-256 string."""
    s = str(value or "").strip().lower()
    if not _SHA256_HEX_RE.match(s):
        raise ValueError(f"Invalid or missing {label} hash: {value!r}")
    return s


def canonical_member_key(rel_posix: str) -> str:
    """Case-insensitive + Unicode NFC canonical key for macOS/Windows collision checks."""
    return unicodedata.normalize("NFC", str(rel_posix)).casefold()


def sanitize_rel_posix_path(rel_path: str) -> str:
    """Validate and normalize a bundle-relative POSIX path safely across macOS/Windows/Linux."""
    orig = str(rel_path or "")
    if not orig or orig.startswith(("/", "\\")) or "\x00" in orig or ":" in orig:
        raise ValueError(f"Unsafe bundle member relative path: {rel_path!r}")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in orig):
        raise ValueError(f"Control character in bundle member path: {rel_path!r}")
    raw = orig.replace("\\", "/")
    if raw.endswith("/") or "//" in raw:
        raise ValueError(f"Unsafe bundle member relative path: {rel_path!r}")
    parts = PurePosixPath(raw).parts
    if not parts:
        raise ValueError(f"Empty bundle member relative path: {rel_path!r}")
    for part in parts:
        if part in ("", ".", "..") or any(ch in part for ch in '<>"|?*'):
            raise ValueError(f"Unsafe path component {part!r} in {rel_path!r}")
        if part.endswith((".", " ")) or part.startswith(" "):
            raise ValueError(f"Leading/trailing dot or space in path component {part!r} in {rel_path!r}")
        # Fold NFKD so Windows superscript device names (COM¹, LPT²) are also caught.
        stem_nfkd = unicodedata.normalize("NFKD", part.split(".")[0]).rstrip(" ").upper()
        if stem_nfkd in _WIN32_RESERVED_STEMS:
            raise ValueError(f"Windows-reserved path component {part!r} in {rel_path!r}")
    norm = "/".join(parts)
    if len(norm) > 200:
        raise ValueError(f"Bundle member path exceeds cross-platform safe length: {norm!r}")
    return norm


def check_member_path_collisions(rel_paths: list[str] | tuple[str, ...]) -> None:
    """Reject case/Unicode NFC duplicates AND file/directory prefix collisions across all OSes."""
    seen_files: dict[str, str] = {}
    seen_dirs: dict[str, str] = {}
    for rp in rel_paths:
        norm = sanitize_rel_posix_path(rp)
        key = canonical_member_key(norm)
        if key in seen_files:
            raise ValueError(f"Case/Unicode colliding bundle paths: {seen_files[key]!r} vs {norm!r}")
        if key in seen_dirs:
            raise ValueError(f"File/directory path collision: {norm!r} collides with directory of {seen_dirs[key]!r}")
        seen_files[key] = norm
        parts = norm.split("/")
        for depth in range(1, len(parts)):
            dkey = canonical_member_key("/".join(parts[:depth]))
            if dkey in seen_files:
                raise ValueError(f"Directory/file path collision: {norm!r} collides with file {seen_files[dkey]!r}")
            seen_dirs.setdefault(dkey, norm)


def resolve_contained_path(root: Path, rel_posix: str) -> Path:
    """Resolve ``rel_posix`` strictly inside ``root`` while rejecting symlinks/junctions."""
    safe_rel = sanitize_rel_posix_path(rel_posix)
    root_res = root.resolve()
    cur = root_res
    for part in safe_rel.split("/"):
        cur = cur / part
        if cur.is_symlink() or getattr(cur, "is_junction", lambda: False)():
            raise ValueError(f"Symlink/junction component refused inside root: {rel_posix!r}")
    target = cur.resolve()
    try:
        target.relative_to(root_res)
    except ValueError as exc:
        raise ValueError(f"Path escapes target root: {rel_posix!r}") from exc
    return target


# ---------------------------------------------------------------------------
# Bounded, Frame-Complete Zstd / Gzip Decompression & Fast Magic Peeking
# ---------------------------------------------------------------------------

def _effective_decompress_cap(compressed_len: int, max_bytes: int, max_ratio: int) -> int:
    mb = max(1, int(max_bytes))
    mr = max(1, int(max_ratio))
    floor = min(mb, _DECOMPRESS_FLOOR_BYTES)
    by_ratio = max(floor, int(compressed_len) * mr)
    return min(mb, by_ratio)


def is_zstd_magic(magic: bytes) -> bool:
    if len(magic) < 4:
        return False
    if magic[:4] == ZSTD_MAGIC:
        return True
    # Zstd skippable frame magic: 0x184D2A50 .. 0x184D2A5F (little-endian: 50..5F 2A 4D 18)
    return 0x50 <= magic[0] <= 0x5F and magic[1:4] == b"\x2a\x4d\x18"


def peek_file_magic(path: str | os.PathLike[str], n: int = 16) -> bytes:
    """Read only the first ``n`` bytes of a file without loading the payload into memory."""
    with Path(path).open("rb") as fh:
        return fh.read(max(1, int(n)))


def decompress_zstd_prefix(
    data_or_path: bytes | str | os.PathLike[str],
    *,
    max_output_bytes: int = 65536,
    max_input_bytes: int = 262144,
) -> bytes:
    """Decompress only the leading ``max_output_bytes`` of a Zstd stream for fast header inspection."""
    import zstandard as zstd  # type: ignore

    if isinstance(data_or_path, (bytes, bytearray, memoryview)):
        raw = bytes(data_or_path[:max_input_bytes])
    else:
        with Path(data_or_path).open("rb") as fh:
            raw = fh.read(max_input_bytes)
    mv = memoryview(raw)
    pos = 0
    n = len(mv)
    dctx = zstd.ZstdDecompressor(max_window_size=1 << 29)
    out = bytearray()
    want = max(16, int(max_output_bytes))

    while pos + 4 <= n and len(out) < want:
        magic = struct.unpack_from("<I", mv, pos)[0]
        if ZSTD_SKIPPABLE_MIN <= magic <= ZSTD_SKIPPABLE_MAX:
            if pos + 8 > n:
                break
            skip_len = struct.unpack_from("<I", mv, pos + 4)[0]
            if pos + 8 + skip_len > n:
                break
            pos += 8 + skip_len
            continue
        if magic != ZSTD_MAGIC_U32:
            raise ValueError(f"Invalid Zstd frame magic 0x{magic:08x} at offset {pos}")
        dobj = dctx.decompressobj()
        while pos < n and len(out) < want:
            step = min(4096, n - pos)
            piece = dobj.decompress(mv[pos : pos + step])
            pos += step
            if piece:
                need = want - len(out)
                out.extend(piece[:need])
            if dobj.eof:
                pos -= len(dobj.unused_data)
                break
        break
    return bytes(out)


def is_angelo_bundle_file_fast(path: str | os.PathLike[str]) -> bool:
    """Return True if ``path`` is an ``ANGBDL01`` multi-scene bundle (reads only 8 bytes)."""
    p = Path(path)
    if not p.is_file():
        return False
    return peek_file_magic(p, 8) == ANGELO_BUNDLE_MAGIC


def is_angelo_single_file_fast(path: str | os.PathLike[str]) -> bool:
    """Return True if ``path`` is a single-scene ``ANGELO01`` file (raw or Zstd-wrapped) without full read."""
    p = Path(path)
    if not p.is_file():
        return False
    head = peek_file_magic(p, 16)
    if head.startswith(ANGELO_MAGIC):
        return True
    if head.startswith(ANGELO_BUNDLE_MAGIC):
        return False
    if is_zstd_magic(head):
        try:
            prefix = decompress_zstd_prefix(p, max_output_bytes=16, max_input_bytes=65536)
            return prefix.startswith(ANGELO_MAGIC)
        except Exception:
            return False
    return False


def decompress_zstd_bytes(
    data: bytes,
    *,
    max_bytes: int = DEFAULT_MAX_DECOMPRESS_BYTES,
    max_ratio: int = DEFAULT_MAX_DECOMPRESS_RATIO,
) -> bytes:
    """Decompress single-frame or multi-frame (seekable) Zstd stream with strict EOF & bomb caps.

    Unlike ``zstandard.stream_reader`` (which silently ignores truncated frames in zstandard 0.25),
    this validates every frame boundary, verifies ``dobj.eof`` on every frame, skips and bounds-checks
    skippable seek-table frames, and aborts decompression bombs immediately.
    """
    import zstandard as zstd  # type: ignore

    mv = memoryview(data)
    n = len(mv)
    if n < 4:
        raise ValueError("Truncated Zstd stream")
    cap = _effective_decompress_cap(n, max_bytes, max_ratio)
    dctx = zstd.ZstdDecompressor(max_window_size=1 << 29)
    chunks: list[bytes] = []
    total_out = 0
    pos = 0
    data_frames = 0

    while pos < n:
        if pos + 4 > n:
            raise ValueError(f"Truncated trailing Zstd frame header at offset {pos}")
        magic = struct.unpack_from("<I", mv, pos)[0]
        if ZSTD_SKIPPABLE_MIN <= magic <= ZSTD_SKIPPABLE_MAX:
            if pos + 8 > n:
                raise ValueError(f"Truncated Zstd skippable frame header at offset {pos}")
            skip_len = struct.unpack_from("<I", mv, pos + 4)[0]
            if pos + 8 + skip_len > n:
                raise ValueError(
                    f"Truncated Zstd skippable frame at offset {pos}: need {skip_len}, have {n - pos - 8}"
                )
            pos += 8 + skip_len
            continue
        if magic != ZSTD_MAGIC_U32:
            raise ValueError(f"Invalid Zstd frame magic 0x{magic:08x} at offset {pos}")

        data_frames += 1
        try:
            fparams = zstd.get_frame_parameters(mv[pos : min(n, pos + 18)])
        except zstd.ZstdError as exc:
            raise ValueError(f"Corrupt Zstd frame header at offset {pos}: {exc}") from exc

        declared = int(getattr(fparams, "content_size", -1))
        unknown_sz = getattr(zstd, "CONTENTSIZE_UNKNOWN", -1)
        error_sz = getattr(zstd, "CONTENTSIZE_ERROR", -2)
        if declared not in (unknown_sz, error_sz) and declared >= 0:
            if total_out + declared > cap:
                raise ValueError(
                    f"Zstd payload declares {total_out + declared} bytes, exceeding safety limit ({cap} bytes)"
                )
            in_step = 65536
        else:
            # Tiny input step prevents unknown-size decompression bombs from allocating large bursts.
            in_step = 512

        dobj = dctx.decompressobj()
        try:
            while pos < n:
                end = min(n, pos + in_step)
                piece = dobj.decompress(mv[pos:end])
                pos = end
                if piece:
                    total_out += len(piece)
                    if total_out > cap:
                        raise ValueError(f"Decompressed Zstd stream exceeds safety limit ({cap} bytes)")
                    chunks.append(piece)
                if dobj.eof:
                    pos -= len(dobj.unused_data)
                    break
        except zstd.ZstdError as exc:
            raise ValueError(f"Corrupt Zstd frame data: {exc}") from exc

        if not dobj.eof:
            raise ValueError("Truncated or incomplete Zstd frame (unexpected EOF)")

    if data_frames == 0:
        raise ValueError("Zstd stream contains no data frames")
    return b"".join(chunks)


def decompress_gzip_bytes(
    data: bytes,
    *,
    max_bytes: int = DEFAULT_MAX_DECOMPRESS_BYTES,
    max_ratio: int = DEFAULT_MAX_DECOMPRESS_RATIO,
) -> bytes:
    """Decompress a gzip ``.blend`` stream with strict truncation & decompression-bomb limits."""
    cap = _effective_decompress_cap(len(data), max_bytes, max_ratio)
    chunks: list[bytes] = []
    total_out = 0
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as gf:
            while True:
                piece = gf.read(65536)
                if not piece:
                    break
                total_out += len(piece)
                if total_out > cap:
                    raise ValueError(f"Decompressed gzip stream exceeds safety limit ({cap} bytes)")
                chunks.append(piece)
    except (EOFError, OSError, zlib.error) as exc:
        raise ValueError(f"Truncated or corrupt gzip .blend stream: {exc}") from exc
    return b"".join(chunks)


def read_blend_raw_bytes(
    path: str | os.PathLike[str],
    *,
    max_bytes: int = DEFAULT_MAX_DECOMPRESS_BYTES,
    max_ratio: int = DEFAULT_MAX_DECOMPRESS_RATIO,
) -> tuple[bytes, str]:
    """Read and decompress a ``.blend`` file (uncompressed, gzip, or zstd) with bomb & truncation checks."""
    p = Path(path)
    st_size = p.stat().st_size
    if st_size > max_bytes:
        raise ValueError(f"Input .blend file exceeds safety size limit ({st_size} > {max_bytes} bytes)")
    raw_disk = p.read_bytes()
    if len(raw_disk) < 12:
        raise ValueError("File is too small to be a valid .blend file")
    if raw_disk.startswith(b"BLENDER"):
        return raw_disk, "uncompressed"
    if raw_disk[:2] == b"\x1f\x8b":
        raw = decompress_gzip_bytes(raw_disk, max_bytes=max_bytes, max_ratio=max_ratio)
        if not raw.startswith(b"BLENDER"):
            raise ValueError("Gzip payload does not start with BLENDER header")
        return raw, "gzip"
    if is_zstd_magic(raw_disk[:4]):
        raw = decompress_zstd_bytes(raw_disk, max_bytes=max_bytes, max_ratio=max_ratio)
        if not raw.startswith(b"BLENDER"):
            raise ValueError("Zstd payload does not start with BLENDER header")
        return raw, "zstd"
    raise ValueError(f"Unrecognized .blend file header: {raw_disk[:8]!r}")


def parse_blend_header(raw: bytes) -> tuple[int, str, str, int]:
    """Return ``(header_size, bhead_kind, endian_prefix, file_version)``."""
    if len(raw) < 12 or not raw.startswith(b"BLENDER"):
        raise ValueError("Not a valid BLENDER stream")
    b7 = raw[7:8]
    if b7 in (b"_", b"-"):
        ptr_size = 4 if b7 == b"_" else 8
        b8 = raw[8:9]
        if b8 not in (b"v", b"V"):
            raise ValueError(f"Invalid BLENDER endian byte: {b8!r}")
        endian = "<" if b8 == b"v" else ">"
        try:
            version = int(raw[9:12].decode("ascii"))
        except ValueError as exc:
            raise ValueError(f"Invalid BLENDER version field: {raw[9:12]!r}") from exc
        kind = "BHead4" if ptr_size == 4 else "SmallBHead8"
        return 12, kind, endian, version

    if len(raw) < 17:
        raise ValueError("Truncated Blender 5.x header")
    try:
        header_size = int(raw[7:9].decode("ascii"))
    except ValueError as exc:
        raise ValueError(f"Invalid BLENDER v1 header size: {raw[7:9]!r}") from exc
    if header_size != 17 or raw[9:10] != b"-" or raw[10:12] != b"01" or raw[12:13] != b"v":
        raise ValueError(f"Unsupported BLENDER v1 header: {raw[:17]!r}")
    try:
        version = int(raw[13:17].decode("ascii"))
    except ValueError as exc:
        raise ValueError(f"Invalid BLENDER 5.x version field: {raw[13:17]!r}") from exc
    return 17, "LargeBHead8", "<", version


def min_blender_version_for_blend(
    bhead_kind: str,
    file_version: int,
    *,
    zstd_compressed: bool = False,
    uses_avif: bool = False,
) -> str:
    """Return the minimum stock Blender version capable of opening this ``.blend`` file."""
    if uses_avif:
        return "5.3"
    if bhead_kind == "LargeBHead8" or int(file_version) >= 500:
        return "5.0"
    major = max(2, int(file_version) // 100)
    minor = max(0, int(file_version) % 100)
    if zstd_compressed and (major, minor) < (3, 0):
        return "3.0"
    return f"{major}.{minor}"


def parse_sdna(dna_bytes: bytes, endian: str = "<") -> SDNAInfo:
    n = len(dna_bytes)
    pos = 0
    if dna_bytes[pos : pos + 4] != b"SDNA":
        raise ValueError("Missing SDNA header")
    pos += 4

    def _align4(p: int) -> int:
        return (p + 3) & ~3

    def _need(count: int, label: str) -> None:
        if pos + count > n:
            raise ValueError(f"Truncated SDNA {label} section")

    _need(8, "NAME")
    if dna_bytes[pos : pos + 4] != b"NAME":
        raise ValueError("Missing SDNA NAME section")
    pos += 4
    n_names = struct.unpack_from(endian + "i", dna_bytes, pos)[0]
    pos += 4
    if n_names < 0 or n_names > MAX_SDNA_ENTRIES:
        raise ValueError(f"Invalid SDNA NAME count: {n_names}")
    names: list[str] = []
    for _ in range(n_names):
        try:
            end = dna_bytes.index(b"\x00", pos)
        except ValueError as exc:
            raise ValueError("Unterminated string in SDNA NAME section") from exc
        names.append(dna_bytes[pos:end].decode("utf-8", errors="replace"))
        pos = end + 1
    pos = _align4(pos)

    _need(8, "TYPE")
    if dna_bytes[pos : pos + 4] != b"TYPE":
        raise ValueError("Missing SDNA TYPE section")
    pos += 4
    n_types = struct.unpack_from(endian + "i", dna_bytes, pos)[0]
    pos += 4
    if n_types < 0 or n_types > MAX_SDNA_ENTRIES:
        raise ValueError(f"Invalid SDNA TYPE count: {n_types}")
    types: list[str] = []
    for _ in range(n_types):
        try:
            end = dna_bytes.index(b"\x00", pos)
        except ValueError as exc:
            raise ValueError("Unterminated string in SDNA TYPE section") from exc
        types.append(dna_bytes[pos:end].decode("utf-8", errors="replace"))
        pos = end + 1
    pos = _align4(pos)

    _need(4 + 2 * n_types, "TLEN")
    if dna_bytes[pos : pos + 4] != b"TLEN":
        raise ValueError("Missing SDNA TLEN section")
    pos += 4
    type_lens = list(struct.unpack_from(f"{endian}{n_types}h", dna_bytes, pos))
    pos += 2 * n_types
    pos = _align4(pos)

    _need(8, "STRC")
    if dna_bytes[pos : pos + 4] != b"STRC":
        raise ValueError("Missing SDNA STRC section")
    pos += 4
    n_structs = struct.unpack_from(endian + "i", dna_bytes, pos)[0]
    pos += 4
    if n_structs < 0 or n_structs > MAX_SDNA_ENTRIES:
        raise ValueError(f"Invalid SDNA STRC count: {n_structs}")
    structs: list[tuple[str, list[tuple[str, str]]]] = []
    for _ in range(n_structs):
        _need(4, "STRC header")
        type_idx, n_fields = struct.unpack_from(endian + "hh", dna_bytes, pos)
        pos += 4
        if not (0 <= type_idx < n_types) or n_fields < 0:
            raise ValueError(f"Corrupt SDNA struct header: type_idx={type_idx}, n_fields={n_fields}")
        _need(4 * n_fields, "STRC fields")
        fields: list[tuple[str, str]] = []
        for _ in range(n_fields):
            ft_idx, fn_idx = struct.unpack_from(endian + "hh", dna_bytes, pos)
            pos += 4
            if not (0 <= ft_idx < n_types) or not (0 <= fn_idx < n_names):
                raise ValueError(f"Corrupt SDNA field index: type={ft_idx}, name={fn_idx}")
            fields.append((types[ft_idx], names[fn_idx]))
        structs.append((types[type_idx], fields))
    return SDNAInfo(names=names, types=types, type_lens=type_lens, structs=structs)


def parse_blend_blocks(
    raw: bytes,
    *,
    strict: bool = True,
) -> tuple[bytes, str, str, int, list[BlendBlock], SDNAInfo | None]:
    """Parse all BHead blocks in a raw ``.blend`` stream.

    When ``strict=True`` (default), requires both a valid ``DNA1`` SDNA block and an ``ENDB``
    terminator with zero trailing garbage/truncated header bytes.
    """
    header_size, kind, endian, version = parse_blend_header(raw)
    header = raw[:header_size]
    if kind == "LargeBHead8":
        fmt = endian + "4siQqq"
        bhead_size = 32
    elif kind == "SmallBHead8":
        fmt = endian + "4siQii"
        bhead_size = 24
    else:
        fmt = endian + "4siIii"
        bhead_size = 20

    blocks: list[BlendBlock] = []
    pos = header_size
    n = len(raw)
    current_owner = b"HEAD"
    sdna_info: SDNAInfo | None = None
    saw_endb = False

    while pos < n:
        if pos + bhead_size > n:
            raise ValueError(f"Truncated BHead header at offset {pos}: need {bhead_size}, have {n - pos}")
        if len(blocks) >= MAX_BLEND_BLOCKS:
            raise ValueError(f"Block count exceeds safety limit ({MAX_BLEND_BLOCKS})")
        if kind == "LargeBHead8":
            code, sdna_nr, old_ptr, length, count = struct.unpack_from(fmt, raw, pos)
        else:
            code, length, old_ptr, sdna_nr, count = struct.unpack_from(fmt, raw, pos)
        if length < 0:
            raise ValueError(f"Negative BHead length {length} at offset {pos}")
        if count < 0:
            raise ValueError(f"Negative BHead count {count} at offset {pos}")
        data_offset = pos + bhead_size
        data_end = data_offset + length
        if data_end > n:
            raise ValueError(f"Truncated block {code!r} at offset {pos}: need {length}, have {n - data_offset}")
        data = raw[data_offset:data_end]
        if code not in (b"DATA", b"ENDB"):
            current_owner = code
        blocks.append(
            BlendBlock(
                code=code,
                sdna_nr=sdna_nr,
                old_ptr=old_ptr,
                length=length,
                count=count,
                bhead_offset=pos,
                bhead_size=bhead_size,
                data_offset=data_offset,
                data=data,
                owner_code=current_owner if code == b"DATA" else code,
            )
        )
        if code == b"DNA1":
            sdna_info = parse_sdna(data, endian)
        pos = data_end
        if code == b"ENDB":
            saw_endb = True
            break

    if strict:
        if not saw_endb:
            raise ValueError("Truncated .blend stream: missing ENDB terminator block")
        if pos != n:
            raise ValueError(f"Trailing bytes after ENDB block: expected EOF at {pos}, got {n}")
        if sdna_info is None:
            raise ValueError("Invalid .blend stream: missing DNA1 SDNA schema block")
    return header, kind, endian, version, blocks, sdna_info


def _sdna_id_name_slice(sdna: SDNAInfo | None, ptr_size: int) -> tuple[int, int] | None:
    """Return ``(byte_offset, max_len)`` of ``ID.name`` from SDNA, or None if unavailable."""
    if sdna is None:
        return None
    type_size_map = {t: int(sz) for t, sz in zip(sdna.types, sdna.type_lens)}
    id_fields = None
    for sname, fields in sdna.structs:
        if sname == "ID":
            id_fields = fields
            break
    if not id_fields:
        return None
    offset = 0
    for ftype, fname in id_fields:
        # Compute array multiplier (e.g. "name[66]" or "name[258]")
        arr_mult = 1
        base_name = fname
        if "[" in fname and "]" in fname:
            base_name = fname.split("[", 1)[0]
            for dim_s in re.findall(r"\[(\d+)\]", fname):
                arr_mult *= int(dim_s)
        is_ptr = base_name.startswith("*") or "(*" in fname
        elem_sz = ptr_size if is_ptr else max(0, type_size_map.get(ftype, 0))
        field_sz = elem_sz * arr_mult
        if base_name == "name" and ftype == "char" and arr_mult >= 4:
            return offset, arr_mult
        offset += field_sz
    return None


def _extract_id_asset_name(blk: BlendBlock, id_name_slice: tuple[int, int] | None) -> str | None:
    if id_name_slice is None or blk.code in _ID_NON_ASSET_CODES:
        return None
    off, maxlen = id_name_slice
    if off + 3 > len(blk.data):
        return None
    raw_name = blk.data[off : min(len(blk.data), off + maxlen)]
    nul = raw_name.find(b"\x00")
    if nul >= 0:
        raw_name = raw_name[:nul]
    if len(raw_name) < 3:
        return None
    # Blender ID names begin with the 2-letter ID code (e.g., b"MECube", b"IMAlbedo.png").
    prefix = blk.code[:2]
    if raw_name[:2] != prefix:
        return None
    return raw_name[2:].decode("utf-8", errors="replace").strip() or None


def analyze_blend_bytes(raw: bytes, *, disk_size: int | None = None, encoding: str = "uncompressed") -> dict:
    """Analyze uncompressed ``.blend`` bytes and return structured size metrics, top named assets & advice."""
    header, kind, _endian, version, blocks, sdna = parse_blend_blocks(raw, strict=True)
    del header

    ptr_size = 4 if kind == "BHead4" else 8
    id_name_slice = _sdna_id_name_slice(sdna, ptr_size)

    by_owner: dict[str, int] = defaultdict(int)
    by_struct: dict[str, int] = defaultdict(int)
    by_asset: dict[tuple[str, str], int] = defaultdict(int)
    bhead_overhead = 0
    current_asset: tuple[str, str] | None = None

    for blk in blocks:
        bhead_overhead += blk.bhead_size
        owner = blk.owner_code.rstrip(b"\x00").decode("ascii", errors="replace")
        by_owner[owner] += blk.length
        sname = (
            sdna.structs[blk.sdna_nr][0]
            if (sdna is not None and 0 <= blk.sdna_nr < len(sdna.structs))
            else f"sdna#{blk.sdna_nr}"
        )
        if blk.code == b"DATA" and blk.sdna_nr == 0:
            sname = f"raw_bytes({owner})"
        by_struct[f"{owner}:{sname}"] += blk.length

        if blk.code != b"DATA":
            extracted = _extract_id_asset_name(blk, id_name_slice)
            current_asset = (owner, extracted) if extracted else None
        if current_asset is not None and current_asset[0] == owner:
            by_asset[current_asset] += blk.length

    raw_size = len(raw)
    disk_bytes = raw_size if disk_size is None else int(disk_size)
    im_bytes = by_owner.get("IM", 0)
    me_bytes = by_owner.get("ME", 0)
    ke_bytes = by_owner.get("KE", 0)
    ac_bytes = by_owner.get("AC", 0)

    top_assets = [
        {
            "owner": own,
            "name": name,
            "bytes": sz,
            "mb": round(sz / 1e6, 3),
            "pct": round(100.0 * sz / max(1, raw_size), 1),
        }
        for (own, name), sz in sorted(by_asset.items(), key=lambda kv: -kv[1])[:10]
    ]

    recommendations: list[str] = []
    if encoding == "uncompressed" and raw_size > 256 * 1024:
        recommendations.append(
            "File is uncompressed: Zstd LDM or bit-exact .angelo cuts size significantly with zero data loss."
        )
    if im_bytes > raw_size * 0.25:
        recommendations.append(
            f"Packed images are {100.0 * im_bytes / max(1, raw_size):.1f}% of raw size: PERCEPTUAL preset "
            "(ORM pack + WebP/AVIF + 16-bit EXR DWAA) typically reduces packed textures 5x-15x."
        )
    if ke_bytes > 2 * 1024 * 1024:
        recommendations.append(
            f"Shape keys are {ke_bytes / 1e6:.2f} MB: bit-exact .angelo Basis-XOR coding crushes unchanged shape-key vertices losslessly."
        )
    if me_bytes + ke_bytes > 4 * 1024 * 1024:
        recommendations.append(
            f"Geometry/weights are {(me_bytes + ke_bytes) / 1e6:.2f} MB: .angelo columnar SoA delta + byte-shuffle cuts geometry well below stock .blend."
        )
    if ac_bytes > 200 * 1024:
        recommendations.append(
            f"Animation curves are {ac_bytes / 1e6:.2f} MB: PERCEPTUAL linear F-curve decimation removes redundant dense baked keyframes."
        )

    return {
        "format": "blend",
        "encoding": encoding,
        "disk_bytes": disk_bytes,
        "disk_mb": round(disk_bytes / 1e6, 3),
        "raw_bytes": raw_size,
        "raw_mb": round(raw_size / 1e6, 3),
        "blender_version": version,
        "min_blender_version": min_blender_version_for_blend(
            kind, version, zstd_compressed=(encoding == "zstd")
        ),
        "bhead_kind": kind,
        "blocks_count": len(blocks),
        "bhead_overhead_bytes": bhead_overhead,
        "by_owner_bytes": dict(sorted(by_owner.items(), key=lambda kv: -kv[1])[:12]),
        "top_payloads_bytes": dict(sorted(by_struct.items(), key=lambda kv: -kv[1])[:12]),
        "top_assets": top_assets,
        "recommendations": recommendations,
    }


def parse_angelo_bundle_manifest(bundle_bytes: bytes, *, disk_bytes: int, path: str = "") -> dict:
    """Inspect a multi-scene ``ANGBDL01`` ``.angelo`` bundle header and member manifest."""
    if len(bundle_bytes) < 12 or bundle_bytes[:8] != ANGELO_BUNDLE_MAGIC:
        raise ValueError(f"Invalid .angelo bundle magic: {bundle_bytes[:8]!r}")
    manifest_len = struct.unpack_from("<I", bundle_bytes, 8)[0]
    if manifest_len == 0 or manifest_len > MAX_MANIFEST_BYTES or 12 + manifest_len > len(bundle_bytes):
        raise ValueError("Corrupt .angelo bundle manifest length")
    manifest = json.loads(bundle_bytes[12 : 12 + manifest_len].decode("utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Corrupt .angelo bundle manifest root")
    members = manifest.get("members") or []
    if not isinstance(members, list) or len(members) > MAX_BUNDLE_MEMBERS:
        raise ValueError("Corrupt .angelo bundle member list")
    raw_total = sum(int(m.get("raw_blend_bytes", 0)) for m in members if isinstance(m, dict))
    return {
        "format": "angelo_bundle",
        "path": path,
        "magic": ANGELO_BUNDLE_MAGIC.decode("ascii"),
        "schema_version": int(manifest.get("schema_version", 1)),
        "main_member": str(manifest.get("main_member") or ""),
        "disk_bytes": disk_bytes,
        "disk_mb": round(disk_bytes / 1e6, 3),
        "raw_bytes": raw_total,
        "raw_mb": round(raw_total / 1e6, 3),
        "compression_ratio": round(raw_total / max(1, disk_bytes), 2),
        "member_count": len(members),
        "members": [
            {
                "rel_path": sanitize_rel_posix_path(str(m.get("rel_path") or "")),
                "angelo_rel_path": sanitize_rel_posix_path(str(m.get("angelo_rel_path") or "")),
                "role": str(m.get("role") or "scene"),
                "angelo_bytes": int(m.get("angelo_bytes", 0)),
                "raw_blend_bytes": int(m.get("raw_blend_bytes", 0)),
                "blend_sha256": str(m.get("blend_sha256") or ""),
            }
            for m in members[:64]
            if isinstance(m, dict)
        ],
    }


def _read_angelo_bundle_manifest_from_file(path: Path, disk_bytes: int) -> dict:
    """Read ONLY the leading manifest JSON of an ``ANGBDL01`` bundle file without reading blobs."""
    with path.open("rb") as fh:
        prefix = fh.read(12)
        if len(prefix) < 12 or prefix[:8] != ANGELO_BUNDLE_MAGIC:
            raise ValueError(f"Invalid .angelo bundle magic: {prefix[:8]!r}")
        manifest_len = struct.unpack_from("<I", prefix, 8)[0]
        if manifest_len == 0 or manifest_len > MAX_MANIFEST_BYTES or 12 + manifest_len > disk_bytes:
            raise ValueError("Corrupt .angelo bundle manifest length")
        manifest_bytes = fh.read(manifest_len)
    return parse_angelo_bundle_manifest(prefix + manifest_bytes, disk_bytes=disk_bytes, path=str(path))


def parse_angelo_header_summary(inner_prefix: bytes, *, disk_bytes: int, path: str = "") -> dict:
    """Inspect decoded ``ANGELO01`` container metadata without requiring NumPy or full decompression."""
    base_min = 8 + struct.calcsize("<BBHHIQ") + 32 + 14 * 8
    if len(inner_prefix) < base_min:
        raise ValueError("Truncated .angelo container")
    if inner_prefix[:8] != ANGELO_MAGIC:
        raise ValueError(f"Invalid .angelo magic: {inner_prefix[:8]!r}")
    kind_id, endian_id, flags, header_len, n_blk, raw_blend_len = struct.unpack_from("<BBHHIQ", inner_prefix, 8)
    pos = 8 + struct.calcsize("<BBHHIQ")
    sha256_hex = inner_prefix[pos : pos + 32].hex()
    pos += 32
    if header_len == 0 or header_len > MAX_HEADER_LEN or pos + header_len + 14 * 8 > len(inner_prefix):
        raise ValueError("Corrupt .angelo header length")
    blend_header = inner_prefix[pos : pos + header_len]
    pos += header_len
    sec_lens = struct.unpack_from("<14Q", inner_prefix, pos)
    kind_map = {0: "BHead4", 1: "SmallBHead8", 2: "LargeBHead8"}
    bhead_kind = kind_map.get(kind_id, f"unknown({kind_id})")
    try:
        _hsz, _hk, _en, file_ver = parse_blend_header(blend_header)
        min_ver = min_blender_version_for_blend(bhead_kind, file_ver, zstd_compressed=True)
    except Exception:
        file_ver = 0
        min_ver = "5.0" if kind_id == 2 else "3.0"
    return {
        "format": "angelo",
        "path": path,
        "magic": ANGELO_MAGIC.decode("ascii"),
        "flags": int(flags),
        "disk_bytes": disk_bytes,
        "disk_mb": round(disk_bytes / 1e6, 3),
        "raw_bytes": int(raw_blend_len),
        "raw_mb": round(raw_blend_len / 1e6, 3),
        "compression_ratio": round(raw_blend_len / max(1, disk_bytes), 2),
        "blender_version": file_ver,
        "min_blender_version": min_ver,
        "bhead_kind": bhead_kind,
        "endian": "<" if endian_id == 0 else ">",
        "blend_header": blend_header.decode("ascii", errors="replace"),
        "blocks_count": int(n_blk),
        "sha256": sha256_hex,
        "section_bytes": list(sec_lens),
    }


def analyze_file(path: str | os.PathLike[str], *, file_checker=None) -> dict:
    """Analyze a ``.blend`` file, single ``.angelo`` scene, multi-scene ``.angelo`` bundle, or workspace dir."""
    p = Path(path)
    if p.is_symlink():
        raise ValueError(f"Refusing symlink input: {p}")
    if not p.exists():
        raise FileNotFoundError(f"Input path does not exist: {p}")
    if file_checker is not None:
        file_checker(p)

    if p.is_dir():
        manifest_file = p / ANGELO_BUNDLE_MANIFEST
        if manifest_file.is_file() and not manifest_file.is_symlink():
            if file_checker is not None:
                file_checker(manifest_file)
            if manifest_file.stat().st_size > MAX_MANIFEST_BYTES:
                raise ValueError(f"{ANGELO_BUNDLE_MANIFEST} exceeds safety limit")
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("Corrupt angelo_bundle.json")
            members = manifest.get("members") or []
            if not isinstance(members, list) or len(members) > MAX_BUNDLE_MEMBERS:
                raise ValueError("Corrupt angelo_bundle.json member list")
            disk_total = manifest_file.stat().st_size
            raw_total = 0
            clean_members = []
            for m in members:
                if not isinstance(m, dict):
                    continue
                ang_rel = sanitize_rel_posix_path(str(m.get("angelo_rel_path") or ""))
                mp = resolve_contained_path(p, ang_rel)
                if mp.is_file() and not mp.is_symlink():
                    if file_checker is not None:
                        file_checker(mp)
                    disk_total += mp.stat().st_size
                raw_total += int(m.get("raw_blend_bytes", 0))
                clean_members.append({
                    "rel_path": sanitize_rel_posix_path(str(m.get("rel_path") or ang_rel)),
                    "angelo_rel_path": ang_rel,
                    "role": str(m.get("role") or "scene"),
                    "angelo_bytes": mp.stat().st_size if mp.is_file() else int(m.get("angelo_bytes", 0)),
                    "raw_blend_bytes": int(m.get("raw_blend_bytes", 0)),
                    "blend_sha256": str(m.get("blend_sha256") or ""),
                })
            return {
                "format": "angelo_directory",
                "path": str(p),
                "main_member": str(manifest.get("main_member") or ""),
                "disk_bytes": disk_total,
                "disk_mb": round(disk_total / 1e6, 3),
                "raw_bytes": raw_total,
                "raw_mb": round(raw_total / 1e6, 3),
                "compression_ratio": round(raw_total / max(1, disk_total), 2),
                "member_count": len(clean_members),
                "members": clean_members[:64],
            }

        # Ordinary folder of .blend / .angelo files (concurrent-edit workspace or studio project)
        files = []
        for f in sorted(p.rglob("*")):
            if f.is_symlink() or not f.is_file():
                continue
            rel_parts = f.relative_to(p).parts
            if any(part.startswith(".") for part in rel_parts):
                continue
            if f.suffix.lower() in (".blend", ".angelo"):
                if file_checker is not None:
                    file_checker(f)
                files.append(f)
        entries = []
        disk_total = 0
        raw_total = 0
        for f in files[:64]:
            sub = analyze_file(f, file_checker=file_checker)
            disk_total += int(sub.get("disk_bytes", 0))
            raw_total += int(sub.get("raw_bytes", 0))
            entries.append({
                "rel_path": f.relative_to(p).as_posix(),
                "format": sub.get("format"),
                "disk_bytes": sub.get("disk_bytes", 0),
                "raw_bytes": sub.get("raw_bytes", 0),
            })
        return {
            "format": "project_directory",
            "path": str(p),
            "file_count": len(files),
            "disk_bytes": disk_total,
            "disk_mb": round(disk_total / 1e6, 3),
            "raw_bytes": raw_total,
            "raw_mb": round(raw_total / 1e6, 3),
            "entries": entries,
            "recommendations": [
                "Pack this multi-file folder into a single .angelo bundle (bundle_mode='BUNDLE') for archiving/sharing, "
                "or into a concurrent .angelo directory (bundle_mode='DIRECTORY') so multiple sessions can edit nested .angelo scenes independently."
            ] if files else [],
        }

    disk_bytes = p.stat().st_size
    head = peek_file_magic(p, 16)
    if head.startswith(ANGELO_BUNDLE_MAGIC):
        return _read_angelo_bundle_manifest_from_file(p, disk_bytes)
    if head.startswith(ANGELO_MAGIC):
        with p.open("rb") as fh:
            prefix = fh.read(512)
        return parse_angelo_header_summary(prefix, disk_bytes=disk_bytes, path=str(p))
    if is_zstd_magic(head):
        prefix = decompress_zstd_prefix(p, max_output_bytes=512, max_input_bytes=65536)
        if prefix.startswith(ANGELO_MAGIC):
            return parse_angelo_header_summary(prefix, disk_bytes=disk_bytes, path=str(p))
    raw, encoding = read_blend_raw_bytes(p)
    rep = analyze_blend_bytes(raw, disk_size=disk_bytes, encoding=encoding)
    rep["path"] = str(p)
    return rep
