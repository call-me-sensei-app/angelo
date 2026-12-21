# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Content-addressed Frame Store & Sparse Sequence Repair (``ANGELO_FRAME_STORE``, v3.2.0)."""

from __future__ import annotations

from collections import OrderedDict
import hashlib, json, math, os, platform, secrets, stat, struct, tempfile, threading, time, zlib  # noqa: E401
from pathlib import Path

from . import shared_replace

SCHEMA_VERSION = "angelo-frame-store:v1"
COHORT_SCHEMA = "sequence-machine:v1"
DEFAULT_MAX_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB default budget
MAX_FRAME_BYTES = 256 * 1024 * 1024  # 256 MiB per-frame safety cap
_EVICT_WATERMARK = 0.90
_STATS_REFRESH_TTL_S = 30.0
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_EXR_SIG = b"\x76\x2f\x31\x01"
_JPG_SOI = b"\xff\xd8"
_JPG_EOI = b"\xff\xd9"
_ALLOWED_EXTS = frozenset({".png", ".exr", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"})


def default_frame_store_dir(fallback_root=None):
    """Resolve the active frame store directory from ``ANGELO_FRAME_STORE`` or fallback."""
    env = os.environ.get("ANGELO_FRAME_STORE", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    if fallback_root:
        return (Path(fallback_root).resolve() / "_frame_store").resolve()
    state = os.environ.get("ANGELO_STATE_DIR", "").strip()
    if state:
        return (Path(state).expanduser().resolve() / "frame_store").resolve()
    uid_tag = f"_{os.getuid()}" if hasattr(os, "getuid") else ""
    return (Path(tempfile.gettempdir()).resolve() / f"angelo_frame_store{uid_tag}").resolve()


def default_max_bytes():
    raw = os.environ.get("ANGELO_FRAME_STORE_MAX_MB", "").strip()
    if raw:
        try:
            mb = float(raw)
            if math.isfinite(mb) and mb > 0.0:
                return int(mb * 1024 * 1024)
        except ValueError:
            pass
    return DEFAULT_MAX_BYTES


def hardware_cohort_id(engine="CYCLES", device="AUTO", backend="", extra=None):
    """Deterministic hardware/driver cohort fingerprint (``sequence-machine:v1``)."""
    payload = {
        "schema": COHORT_SCHEMA,
        "os": platform.system().lower(),
        "arch": platform.machine().lower(),
        "engine": str(engine or "CYCLES").upper(),
        "device": str(device or "AUTO").upper(),
        "backend": str(backend or "").upper(),
    }
    if extra:
        payload["extra"] = extra
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()[:16]
    return f"{payload['os']}-{payload['arch']}-{payload['engine'].lower()}-{digest}"


def _read_regular_bytes(path, *, max_bytes=MAX_FRAME_BYTES):
    """Read a regular non-symlink file safely (delete-sharing + ``nofollow``, bounded size)."""
    with shared_replace.open_file(path, nofollow=True) as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("not a regular file")
        if st.st_size <= 0:
            raise ValueError("empty file")
        if st.st_size > max_bytes:
            raise ValueError(f"file exceeds {max_bytes} bytes")
        chunks, total = [], 0
        while True:
            buf = fh.read(1024 * 1024)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise ValueError(f"file exceeds {max_bytes} bytes")
            chunks.append(buf)
        return b"".join(chunks)


def sha256_file(path, chunk_size=1024 * 1024):
    h = hashlib.sha256()
    with shared_replace.open_file(path, nofollow=True) as fh:
        while True:
            buf = fh.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def hash_external_assets(paths):
    """Return sorted ``{label: sha256}`` digest map without basename collisions."""
    out = {}
    used = set()
    for item in paths or ():
        if isinstance(item, (tuple, list)) and len(item) == 2:
            label, p = str(item[0]), Path(item[1])
        else:
            p = Path(item)
            label = p.name if p.name not in used else str(p.resolve())
        used.add(label)
        try:
            st = os.lstat(p)
            if stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode):
                out[label] = sha256_file(p)
            else:
                out[label] = "missing"
        except OSError:
            out[label] = "missing"
    return dict(sorted(out.items()))


def compute_frame_key(*, scene_digest, frame, render_settings=None, pass_name="BEAUTY", asset_digests=None, cohort=""):
    """Compute canonical SHA-256 content key for one rendered frame."""
    canon = {
        "schema": SCHEMA_VERSION, "scene_digest": str(scene_digest or ""),
        "frame": int(frame), "pass": str(pass_name or "BEAUTY").upper(),
        "settings": render_settings if isinstance(render_settings, dict) else {},
        "assets": dict(sorted((asset_digests or {}).items())), "cohort": str(cohort or ""),
    }
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _verify_png(data):
    if len(data) < 45 or not data.startswith(_PNG_SIG):
        return False, "invalid PNG signature"
    pos = 8
    saw_ihdr = saw_idat = saw_iend = False
    total = len(data)
    while pos + 12 <= total:
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_end = pos + 8 + length
        if chunk_end + 4 > total:
            return False, f"truncated PNG chunk {ctype!r}"
        expected_crc = struct.unpack(">I", data[chunk_end : chunk_end + 4])[0]
        actual_crc = zlib.crc32(data[pos + 4 : chunk_end]) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            return False, f"corrupt PNG CRC in {ctype!r}"
        if ctype == b"IHDR":
            if length != 13:
                return False, "invalid IHDR length"
            w, h = struct.unpack(">II", data[pos + 8 : pos + 16])
            if w <= 0 or h <= 0:
                return False, "zero PNG dimensions"
            saw_ihdr = True
        elif ctype == b"IDAT":
            saw_idat = True
        elif ctype == b"IEND":
            saw_iend = True
            break
        pos = chunk_end + 4
    if not (saw_ihdr and saw_idat and saw_iend):
        return False, "incomplete PNG chunks (missing IHDR/IDAT/IEND)"
    return True, "ok"


def _verify_format_bytes(raw, ext):
    if ext == ".png":
        return _verify_png(raw)
    if ext == ".exr":
        if len(raw) < 32 or not raw.startswith(_EXR_SIG):
            return False, "invalid EXR header"
    elif ext in {".jpg", ".jpeg"}:
        if len(raw) < 16 or not raw.startswith(_JPG_SOI) or _JPG_EOI not in raw[-16:]:
            return False, "invalid JPEG markers"
    elif ext == ".webp":
        if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
            return False, "invalid WebP header"
    elif ext in {".tif", ".tiff"}:
        if len(raw) < 8 or raw[:4] not in {b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"}:
            return False, "invalid TIFF header"
    return True, "ok"


def verify_frame_integrity(path, expected_sha256=None):
    """Verify rendered frame exists, is a regular non-symlink file, and passes format/hash checks."""
    p = Path(path)
    try:
        raw = _read_regular_bytes(p)
    except (OSError, ValueError) as exc:
        return False, str(exc)
    ok, reason = _verify_format_bytes(raw, p.suffix.lower())
    if not ok:
        return False, reason
    if expected_sha256:
        if hashlib.sha256(raw).hexdigest() != str(expected_sha256).lower():
            return False, "sha256 mismatch"
    return True, "ok"


class FrameStore:
    """Thread-safe, O(1)-LRU byte-budgeted content-addressed store for rendered sequence frames."""

    def __init__(self, root=None, *, max_bytes=None):
        self.root = Path(root).resolve() if root else default_frame_store_dir()
        self.max_bytes = max(1024 * 1024, int(default_max_bytes() if max_bytes is None else max_bytes))
        self._objects_dir = self.root / "objects"
        self._lock = threading.RLock()
        self._index = OrderedDict()  # key -> (ext, size_bytes)
        self._total_bytes = 0
        self._hydrated = False
        self._last_scan = 0.0
        self._hits = 0
        self._misses = 0
        self._repairs = 0
        self._evictions = 0
        self._ensure_dirs()

    def _ensure_dirs(self):
        if self.root.is_symlink():
            raise PermissionError(f"Refusing symlink frame store root: {self.root}")
        self._objects_dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                self.root.chmod(0o700)
            except OSError:
                pass

    @staticmethod
    def _validate_key(key):
        k = str(key or "").strip().lower()
        if len(k) != 64 or any(ch not in "0123456789abcdef" for ch in k):
            raise ValueError(f"Invalid frame store key: {key!r}")
        return k

    @staticmethod
    def _validate_ext(ext):
        e = str(ext or ".png").strip().lower()
        if not e.startswith("."):
            e = "." + e
        if e not in _ALLOWED_EXTS:
            raise ValueError(f"Unsupported frame extension: {ext!r}")
        return e

    def _entry_paths(self, key, ext=".png"):
        k = self._validate_key(key)
        e = self._validate_ext(ext)
        shard = self._objects_dir / k[:2]
        return shard / f"{k}{e}", shard / f"{k}.meta.json"

    def _read_meta(self, meta_path):
        if not meta_path.is_file() or meta_path.is_symlink():
            return None
        try:
            data = json.loads(shared_replace.read_text(meta_path))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def _hydrate_locked(self, *, force=False):
        if self._hydrated and not force:
            return
        found = []
        if self._objects_dir.is_dir():
            try:
                for shard_ent in os.scandir(self._objects_dir):
                    if not shard_ent.is_dir(follow_symlinks=False):
                        continue
                    for ent in os.scandir(shard_ent.path):
                        name = ent.name
                        if name.endswith(".meta.json") or name.startswith("."):
                            continue
                        stem, ext = os.path.splitext(name)
                        if len(stem) != 64 or ext.lower() not in _ALLOWED_EXTS:
                            continue
                        try:
                            st = ent.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if not stat.S_ISREG(st.st_mode):
                            continue
                        found.append((st.st_mtime, stem.lower(), ext.lower(), st.st_size))
            except OSError:
                pass
        found.sort(key=lambda item: item[0])
        self._index.clear()
        total = 0
        for _mt, k, ext, sz in found:
            self._index[k] = (ext, sz)
            total += sz
        self._total_bytes = total
        self._hydrated = True
        self._last_scan = time.monotonic()

    def _drop_index_locked(self, key):
        old = self._index.pop(key, None)
        if old is not None:
            self._total_bytes = max(0, self._total_bytes - old[1])

    def lookup_meta(self, key):
        """Return custom metadata dict for ``key``, or empty dict if absent."""
        k = self._validate_key(key)
        with self._lock:
            meta = self._read_meta(self._objects_dir / k[:2] / f"{k}.meta.json")
            inner = (meta or {}).get("meta")
            return dict(inner) if isinstance(inner, dict) else {}

    def lookup(self, key, *, ext=None):
        """Return verified cached frame Path or None (safely purging corrupted entries)."""
        k = self._validate_key(key)
        want_ext = self._validate_ext(ext) if ext is not None else None
        with self._lock:
            shard = self._objects_dir / k[:2]
            meta_path = shard / f"{k}.meta.json"
            meta = self._read_meta(meta_path)
            if meta is None:
                self._misses += 1
                return None
            try:
                stored_ext = self._validate_ext(meta.get("ext") or want_ext or ".png")
            except ValueError:
                meta_path.unlink(missing_ok=True)
                self._drop_index_locked(k)
                self._repairs += 1
                self._misses += 1
                return None
            if want_ext is not None and want_ext != stored_ext:
                self._misses += 1
                return None
            blob_path = shard / f"{k}{stored_ext}"
            if blob_path.parent != shard or blob_path.is_symlink() or not verify_frame_integrity(
                blob_path, expected_sha256=meta.get("sha256"),
            )[0]:
                if not blob_path.is_symlink() and blob_path.parent == shard:
                    blob_path.unlink(missing_ok=True)
                meta_path.unlink(missing_ok=True)
                self._drop_index_locked(k)
                self._repairs += 1
                self._misses += 1
                return None
            if k in self._index:
                self._index.move_to_end(k)
            elif self._hydrated:
                try:
                    sz = blob_path.stat().st_size
                    self._index[k] = (stored_ext, sz)
                    self._total_bytes += sz
                except OSError:
                    pass
            try:
                os.utime(blob_path, None)
            except OSError:
                pass
            self._hits += 1
            return blob_path

    def put(self, key, src_path, *, metadata=None):
        """Single-pass verify, hash, and atomically store a rendered frame under ``key``."""
        k = self._validate_key(key)
        src = Path(src_path)
        ext = self._validate_ext(src.suffix or ".png")
        raw = _read_regular_bytes(src)
        ok, reason = _verify_format_bytes(raw, ext)
        if not ok:
            raise ValueError(f"Refusing to cache invalid frame {src}: {reason}")
        digest = hashlib.sha256(raw).hexdigest()
        size = len(raw)
        blob_path, meta_path = self._entry_paths(k, ext)
        blob_path.parent.mkdir(parents=True, exist_ok=True)
        meta = {
            "schema": SCHEMA_VERSION,
            "key": k,
            "ext": ext,
            "sha256": digest,
            "bytes": int(size),
            "stored_at": time.time(),
            "meta": dict(metadata) if isinstance(metadata, dict) else {},
        }
        with self._lock:
            self._hydrate_locked()
            self._atomic_write_bytes(blob_path, raw)
            self._atomic_write_bytes(meta_path, json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8"))
            self._drop_index_locked(k)
            self._index[k] = (ext, size)
            self._total_bytes += size
            self._evict_locked()
        return blob_path

    def materialize(self, key, dest_path, *, ext=None, prefer_hardlink=False):
        """Copy (or hardlink) a verified cached frame atomically to ``dest_path``. Returns bool."""
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            cached = self.lookup(key, ext=ext)
            if cached is None:
                return False
            if prefer_hardlink:
                tmp = dest.parent / f".angelo_hl_{os.getpid()}_{secrets.token_hex(4)}{dest.suffix}"
                try:
                    os.link(cached, tmp)
                    shared_replace.replace(tmp, dest)
                    return True
                except OSError:
                    tmp.unlink(missing_ok=True)
            try:
                raw = _read_regular_bytes(cached)
            except (OSError, ValueError):
                return False
        self._atomic_write_bytes(dest, raw)
        return True

    def plan_sparse_frames(self, frames, key_fn, *, ext=".png", existing_dest_fn=None):
        """Classify requested ``frames`` into cache hits vs dirty/missing frames to render."""
        ordered = [int(f) for f in frames]
        keys, cached_frames, dirty_frames, repaired_frames = {}, [], [], []
        for f in ordered:
            k = self._validate_key(key_fn(f))
            keys[f] = k
            if self.lookup(k, ext=ext) is not None:
                cached_frames.append(f)
                continue
            if callable(existing_dest_fn):
                dest = existing_dest_fn(f)
                if dest and Path(dest).exists() and not verify_frame_integrity(dest)[0]:
                    repaired_frames.append(f)
            dirty_frames.append(f)
        total = len(ordered)
        return {
            "requested": ordered, "cached_frames": cached_frames,
            "dirty_frames": dirty_frames, "repaired_frames": repaired_frames,
            "cached_count": len(cached_frames), "dirty_count": len(dirty_frames),
            "total_count": total, "hit_rate": round((len(cached_frames) / total), 4) if total else 0.0,
            "keys": keys,
        }

    def _atomic_write_bytes(self, dest, data):
        fd, tmp_name = tempfile.mkstemp(prefix=".angelo_fs_", dir=str(dest.parent))
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            shared_replace.replace(tmp, dest)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    def _evict_locked(self):
        if self._total_bytes <= self.max_bytes:
            return
        target = int(self.max_bytes * _EVICT_WATERMARK)
        while self._index and self._total_bytes > target:
            k, (ext, sz) = self._index.popitem(last=False)
            shard = self._objects_dir / k[:2]
            (shard / f"{k}{ext}").unlink(missing_ok=True)
            (shard / f"{k}.meta.json").unlink(missing_ok=True)
            self._total_bytes = max(0, self._total_bytes - sz)
            self._evictions += 1

    def stats(self, *, refresh=False):
        """Return store statistics in O(1) (TTL-refreshed for cross-process worker visibility)."""
        with self._lock:
            if refresh or not self._hydrated or (time.monotonic() - self._last_scan) > _STATS_REFRESH_TTL_S:
                self._hydrate_locked(force=True)
            return {
                "root": str(self.root), "entries": len(self._index), "total_bytes": self._total_bytes,
                "max_bytes": self.max_bytes, "hits": self._hits, "misses": self._misses,
                "repairs": self._repairs, "evictions": self._evictions,
            }

    def clear(self):
        with self._lock:
            removed = 0
            if self._objects_dir.is_dir():
                for shard_ent in os.scandir(self._objects_dir):
                    if not shard_ent.is_dir(follow_symlinks=False):
                        continue
                    for ent in os.scandir(shard_ent.path):
                        if ent.is_file(follow_symlinks=False):
                            try:
                                os.unlink(ent.path)
                                removed += 0 if ent.name.endswith(".meta.json") else 1
                            except OSError:
                                pass
            self._index.clear()
            self._total_bytes = 0
            self._hydrated = True
            self._last_scan = time.monotonic()
            return {"removed": removed, "root": str(self.root)}
