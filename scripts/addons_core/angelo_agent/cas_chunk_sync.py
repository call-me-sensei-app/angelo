# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Content-addressed chunk sync (CAS) for delta scene uploads to ``angelo-server`` (v3.2.0).

Reuses Angelo's ``snapshot_blocks`` (native C++ segmenter inside Blender when available, pure
Python ``BlendSegmenter`` fallback) so uncompressed ``.blend`` files split on Blender 5.3 DNA
block boundaries (92-99% chunk reuse across iterative edits). Features O(1) in-memory LRU
eviction, lock-free streaming assembly with strict ``max_bytes`` amplification defense, bounded
zlib wire decompression, and Windows-safe ``shared_replace`` atomic writes.
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import os
from pathlib import Path
import stat
import tempfile
import threading
import zlib

from . import shared_replace, snapshot_blocks

SCHEMA_VERSION = "angelo-cas:v1"
DEFAULT_CAS_MAX_BYTES = 4 * 1024 * 1024 * 1024  # 4 GiB default chunk cache budget
DEFAULT_MAX_ASSEMBLED_BYTES = 256 * 1024 * 1024  # 256 MiB hard assembly cap (matches MAX_UPLOAD_BYTES)
MAX_CHUNK_BYTES = 2 * 1024 * 1024  # 2 MiB hard per-chunk cap
MAX_MANIFEST_CHUNKS = 65536
_EVICT_WATERMARK = 0.90


class PayloadTooLargeError(ValueError):
    """Raised when a chunk or assembled manifest exceeds configured byte caps (HTTP 413)."""


def default_cas_dir(fallback_root=None):
    env = os.environ.get("ANGELO_CAS_DIR", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    if fallback_root:
        return (Path(fallback_root).resolve() / "_cas_chunks").resolve()
    state = os.environ.get("ANGELO_STATE_DIR", "").strip()
    if state:
        return (Path(state).expanduser().resolve() / "cas_chunks").resolve()
    uid_tag = f"_{os.getuid()}" if hasattr(os, "getuid") else ""
    return (Path(tempfile.gettempdir()).resolve() / f"angelo_cas_chunks{uid_tag}").resolve()


def validate_sha256(digest):
    if not isinstance(digest, str):
        raise ValueError(f"Invalid SHA-256 chunk digest type: {type(digest).__name__}")
    s = digest.strip().lower()
    if len(s) != 64 or any(c not in "0123456789abcdef" for c in s):
        raise ValueError(f"Invalid SHA-256 chunk digest: {digest!r}")
    return s


def _read_chunk_file(path):
    """Read a regular non-symlink chunk file with delete-sharing, ``nofollow``, and strict size cap."""
    p = Path(path)
    with shared_replace.open_file(p, nofollow=True) as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Invalid chunk file: {p.name}")
        if st.st_size > MAX_CHUNK_BYTES:
            raise PayloadTooLargeError(f"Chunk on disk exceeds {MAX_CHUNK_BYTES} B")
        parts, total = [], 0
        while True:
            buf = fh.read(262144)
            if not buf:
                break
            total += len(buf)
            if total > MAX_CHUNK_BYTES:
                raise PayloadTooLargeError(f"Chunk on disk exceeds {MAX_CHUNK_BYTES} B")
            parts.append(buf)
        return b"".join(parts)


def chunk_file_manifest(file_path):
    """Stream ``file_path`` through ``BlendSegmenter`` and return a deterministic CAS manifest."""
    fp = Path(file_path).resolve()
    size = fp.stat().st_size
    whole = hashlib.sha256()
    chunks = []
    offset = 0
    with shared_replace.open_file(fp, nofollow=True) as fh:
        seg = snapshot_blocks.BlendSegmenter(fh, size)
        for piece in seg:
            if not piece:
                continue
            whole.update(piece)
            digest = hashlib.sha256(piece).hexdigest()
            chunks.append({"sha256": digest, "offset": offset, "size": len(piece)})
            offset += len(piece)
        fmt = seg.format
    if offset != size:
        raise ValueError(f"Chunked byte count mismatch for {fp}: {offset} != {size}")
    return {
        "schema": SCHEMA_VERSION,
        "file_sha256": whole.hexdigest(),
        "total_bytes": int(size),
        "ext": fp.suffix.lower() or ".blend",
        "format": str(fmt),
        "chunks": chunks,
    }


def read_chunk_slice(file_path, offset, size):
    """Read one exact chunk slice from ``file_path``."""
    with shared_replace.open_file(file_path, nofollow=True) as fh:
        fh.seek(int(offset))
        data = fh.read(int(size))
    if len(data) != int(size):
        raise ValueError(f"Short read on chunk slice offset={offset} size={size}: got {len(data)}")
    return data


def compress_chunk(data):
    """Fast level-1 zlib compression for wire transport when it reduces byte count."""
    comp = zlib.compress(data, level=1)
    if len(comp) < len(data):
        return comp, True
    return data, False


def decompress_chunk(data, *, max_bytes=MAX_CHUNK_BYTES):
    """Bounded zlib decompression preventing zip-bomb memory expansion."""
    try:
        decomp = zlib.decompressobj()
        out = decomp.decompress(data, max_bytes + 1)
        if len(out) > max_bytes or decomp.unconsumed_tail:
            raise PayloadTooLargeError(f"Decompressed chunk exceeds maximum size ({max_bytes} B)")
        tail = decomp.flush(max_bytes - len(out) + 1)
        out += tail
        if len(out) > max_bytes or not decomp.eof:
            raise PayloadTooLargeError(f"Decompressed chunk exceeds maximum size ({max_bytes} B)")
        return out
    except zlib.error as exc:
        raise ValueError(f"Corrupt zlib-compressed chunk: {exc}") from exc


class CasChunkStore:
    """Thread-safe, O(1)-LRU byte-budgeted SHA-256 chunk store for ``angelo-server``."""

    def __init__(self, root=None, *, max_bytes=DEFAULT_CAS_MAX_BYTES):
        self.root = Path(root).resolve() if root else default_cas_dir()
        self.max_bytes = max(8 * 1024 * 1024, int(max_bytes or DEFAULT_CAS_MAX_BYTES))
        self._chunks_dir = self.root / "chunks"
        self._lock = threading.RLock()
        self._index = OrderedDict()  # sha256 -> size_bytes
        self._total_bytes = 0
        self._hydrated = False
        self._dedup_hits = 0
        self._bytes_received = 0
        self._bytes_reused = 0
        self._evictions = 0
        if self.root.is_symlink():
            raise PermissionError(f"Refusing symlink CAS root: {self.root}")
        self._chunks_dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                self.root.chmod(0o700)
            except OSError:
                pass

    def _chunk_path(self, sha256_hex):
        h = validate_sha256(sha256_hex)
        return self._chunks_dir / h[:2] / h

    def _hydrate_locked(self):
        if self._hydrated:
            return
        found = []
        if self._chunks_dir.is_dir():
            try:
                for shard_ent in os.scandir(self._chunks_dir):
                    if not shard_ent.is_dir(follow_symlinks=False):
                        continue
                    for ent in os.scandir(shard_ent.path):
                        if ent.name.startswith(".") or len(ent.name) != 64:
                            continue
                        try:
                            st = ent.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat.S_ISREG(st.st_mode):
                            found.append((st.st_mtime, ent.name.lower(), st.st_size))
            except OSError:
                pass
        found.sort(key=lambda item: item[0])
        self._index.clear()
        total = 0
        for _mt, h, sz in found:
            self._index[h] = sz
            total += sz
        self._total_bytes = total
        self._hydrated = True

    def has_chunk(self, sha256_hex):
        p = self._chunk_path(sha256_hex)
        return p.is_file() and not p.is_symlink()

    def missing_hashes(self, hashes):
        """Return unique missing SHA-256 digests preserving caller order."""
        seen = set()
        missing = []
        present = 0
        with self._lock:
            self._hydrate_locked()
            for raw in hashes or ():
                h = validate_sha256(raw)
                if h in seen:
                    continue
                seen.add(h)
                p = self._chunk_path(h)
                if p.is_file() and not p.is_symlink():
                    if h in self._index:
                        self._index.move_to_end(h)
                    present += 1
                else:
                    old_sz = self._index.pop(h, None)
                    if old_sz is not None:
                        self._total_bytes = max(0, self._total_bytes - old_sz)
                    missing.append(h)
            self._dedup_hits += present
        return missing

    def put_chunk(self, expected_sha256, raw_bytes, *, compressed=False):
        """Verify SHA-256 of chunk payload, store atomically, and return ``(path, size_bytes)``."""
        h = validate_sha256(expected_sha256)
        payload = decompress_chunk(raw_bytes) if compressed else bytes(raw_bytes)
        if len(payload) > MAX_CHUNK_BYTES:
            raise PayloadTooLargeError(f"Chunk exceeds limit ({len(payload)} > {MAX_CHUNK_BYTES} B)")
        actual = hashlib.sha256(payload).hexdigest()
        if actual != h:
            raise ValueError(f"Chunk SHA-256 mismatch: expected {h}, got {actual}")
        dest = self._chunk_path(h)
        dest.parent.mkdir(parents=True, exist_ok=True)
        size = len(payload)
        with self._lock:
            self._hydrate_locked()
            if not (dest.is_file() and not dest.is_symlink()):
                if dest.is_symlink():
                    dest.unlink(missing_ok=True)
                fd, tmp_name = tempfile.mkstemp(prefix=".angelo_cas_", dir=str(dest.parent))
                tmp = Path(tmp_name)
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(payload)
                    shared_replace.replace(tmp, dest)
                except Exception:
                    tmp.unlink(missing_ok=True)
                    raise
                old_sz = self._index.pop(h, None)
                if old_sz is not None:
                    self._total_bytes = max(0, self._total_bytes - old_sz)
                self._index[h] = size
                self._total_bytes += size
                self._bytes_received += size
                self._evict_locked()
            else:
                if h in self._index:
                    self._index.move_to_end(h)
        return dest, size

    def assemble_file(self, manifest, dest_path, *, max_bytes=DEFAULT_MAX_ASSEMBLED_BYTES):
        """Stream manifest chunks into ``dest_path`` with strict size cap and whole-file SHA-256 check."""
        if not isinstance(manifest, dict):
            raise ValueError("Manifest must be a dict")
        expected_whole = validate_sha256(manifest.get("file_sha256"))
        chunks = manifest.get("chunks")
        if not isinstance(chunks, list) or not chunks or len(chunks) > MAX_MANIFEST_CHUNKS:
            raise ValueError("Manifest must contain a bounded non-empty chunk list")
        cap = max(1, int(max_bytes))
        expected_size = manifest.get("total_bytes")
        if expected_size is not None:
            if isinstance(expected_size, bool) or not isinstance(expected_size, int):
                raise ValueError("Manifest total_bytes must be an integer")
            if expected_size < 0:
                raise ValueError("Manifest total_bytes must be non-negative")
            if expected_size > cap:
                raise PayloadTooLargeError(f"Manifest total_bytes ({expected_size}) exceeds limit ({cap} B)")

        # Resolve ordered chunk paths under lock (touching LRU), then perform I/O lock-free!
        ordered = []
        with self._lock:
            self._hydrate_locked()
            for entry in chunks:
                raw_h = entry.get("sha256") if isinstance(entry, dict) else entry
                h = validate_sha256(raw_h)
                cp = self._chunk_path(h)
                if not cp.is_file() or cp.is_symlink():
                    raise FileNotFoundError(f"Missing CAS chunk {h}")
                if h in self._index:
                    self._index.move_to_end(h)
                ordered.append((h, cp))

        dest = Path(dest_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".angelo_asm_", dir=str(dest.parent))
        tmp = Path(tmp_name)
        whole = hashlib.sha256()
        total_written = 0
        try:
            with os.fdopen(fd, "wb") as out_fh:
                for h, cp in ordered:
                    try:
                        data = _read_chunk_file(cp)
                    except FileNotFoundError as exc:
                        raise FileNotFoundError(f"Missing CAS chunk {h}") from exc
                    if total_written + len(data) > cap:
                        raise PayloadTooLargeError(f"Assembled file exceeds limit ({cap} B)")
                    out_fh.write(data)
                    whole.update(data)
                    total_written += len(data)
            actual_whole = whole.hexdigest()
            if actual_whole != expected_whole:
                # Diagnose and purge any corrupted chunk on disk only on mismatch (1x SHA-256 happy path).
                for h, cp in ordered:
                    try:
                        data = _read_chunk_file(cp)
                        if hashlib.sha256(data).hexdigest() != h:
                            with self._lock:
                                cp.unlink(missing_ok=True)
                                old = self._index.pop(h, None)
                                if old is not None:
                                    self._total_bytes = max(0, self._total_bytes - old)
                    except OSError:
                        pass
                raise ValueError(f"Assembled file SHA-256 mismatch: expected {expected_whole}, got {actual_whole}")
            if expected_size is not None and expected_size != total_written:
                raise ValueError(f"Assembled file size mismatch: expected {expected_size}, got {total_written}")
            shared_replace.replace(tmp, dest)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        with self._lock:
            self._bytes_reused += total_written
        return {"path": str(dest), "sha256": expected_whole, "bytes": total_written, "chunks": len(ordered)}

    def _evict_locked(self):
        if self._total_bytes <= self.max_bytes:
            return
        target = int(self.max_bytes * _EVICT_WATERMARK)
        while self._index and self._total_bytes > target:
            h, sz = self._index.popitem(last=False)
            self._chunk_path(h).unlink(missing_ok=True)
            self._total_bytes = max(0, self._total_bytes - sz)
            self._evictions += 1

    def stats(self):
        """Return O(1) store telemetry (no directory scan after initial hydration)."""
        with self._lock:
            self._hydrate_locked()
            return {
                "root": str(self.root),
                "chunks": len(self._index),
                "total_bytes": self._total_bytes,
                "max_bytes": self.max_bytes,
                "dedup_hits": self._dedup_hits,
                "bytes_received": self._bytes_received,
                "bytes_reused": self._bytes_reused,
                "evictions": self._evictions,
            }
