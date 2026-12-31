# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Versioned binary frame cache (AGAF v1) for Angelo Coupled Airflow & Flow View (NO_NUMPY_OK header read).

Supports independently seekable frames, CRC32 payload validation, recipe-digest matching,
and atomic file replacement so Flow View never loads corrupt or stale velocity fields.
"""

import json
import math
import os
from pathlib import Path
import stat
import struct
import uuid
import zlib

MAGIC = b"AGAF0001"
_HDR_FMT = "<8sIII"  # magic, version, header_json_len, frame_count
_HDR_SIZE = struct.calcsize(_HDR_FMT)
_IDX_FMT = "<iQII"  # frame_number, byte_offset, payload_len, crc32
_IDX_SIZE = struct.calcsize(_IDX_FMT)


class AirflowCacheError(ValueError):
    """Raised when an AGAF airflow cache is missing, truncated, or fails CRC validation."""


def verify_safe_cache_destination(dst_path):
    """Refuse overwriting an unrelated non-AGAF file when publishing an airflow cache."""
    dp = Path(dst_path)
    try:
        info = dp.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise AirflowCacheError(f"Refusing to overwrite non-file airflow cache destination: {dp}")
    try:
        with open(dp, "rb") as fp:
            head = fp.read(len(MAGIC))
    except OSError as exc:
        raise AirflowCacheError(f"Cannot inspect existing airflow cache destination {dp}: {exc}") from exc
    if head != MAGIC:
        raise AirflowCacheError(
            f"Refusing to overwrite non-AGAF file at {dp!s} (expected magic {MAGIC!r})"
        )
    return info


class AirflowCacheWriter:
    """Writes independently seekable zlib-compressed velocity/pressure/solid airflow frames."""

    def __init__(self, path, *, nx, ny, nz, dx, domain_min, recipe_digest="", fps=24.0, backend="CPU"):
        self.path = Path(path).absolute()
        verify_safe_cache_destination(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.meta = {
            "version": 1,
            "nx": int(nx), "ny": int(ny), "nz": int(nz),
            "dx": float(dx),
            "domain_min": [float(v) for v in domain_min],
            "recipe_digest": str(recipe_digest or ""),
            "fps": float(fps),
            "backend": str(backend or "CPU"),
        }
        self._frames = []  # list of (frame_num, compressed_bytes, crc32, stats_dict, dtype_tag)
        self._frame_nums = set()

    def append_frame(self, frame_num, vel_xyz, pressure, solid_mask, *, stats=None):
        import numpy as np

        fnum = int(frame_num)
        if fnum in self._frame_nums:
            raise AirflowCacheError(f"Duplicate airflow cache frame number: {fnum}")
        nx, ny, nz = self.meta["nx"], self.meta["ny"], self.meta["nz"]
        v_f32 = np.ascontiguousarray(vel_xyz, dtype=np.float32).reshape(nz, ny, nx, 3)
        p_f32 = np.ascontiguousarray(pressure, dtype=np.float32).reshape(nz, ny, nx)
        s_u8 = np.ascontiguousarray(solid_mask, dtype=np.uint8).reshape(nz, ny, nx)
        if not np.all(np.isfinite(v_f32)) or not np.all(np.isfinite(p_f32)):
            raise AirflowCacheError(f"Refusing to cache non-finite airflow field at frame {fnum}")
        max_abs = max(
            float(np.max(np.abs(v_f32))) if v_f32.size else 0.0,
            float(np.max(np.abs(p_f32))) if p_f32.size else 0.0,
        )
        # Promote to float32 automatically whenever values approach float16 saturation (65504) to forbid +/-Inf!
        if max_abs > 50000.0:
            v_enc = np.ascontiguousarray(v_f32, dtype="<f4")
            p_enc = np.ascontiguousarray(p_f32, dtype="<f4")
            dtype_tag = "f4"
        else:
            v_enc = np.ascontiguousarray(v_f32, dtype="<f2")
            p_enc = np.ascontiguousarray(p_f32, dtype="<f2")
            if not np.all(np.isfinite(v_enc)) or not np.all(np.isfinite(p_enc)):
                v_enc = np.ascontiguousarray(v_f32, dtype="<f4")
                p_enc = np.ascontiguousarray(p_f32, dtype="<f4")
                dtype_tag = "f4"
            else:
                dtype_tag = "f2"
        raw = v_enc.tobytes() + p_enc.tobytes() + s_u8.tobytes()
        comp = zlib.compress(raw, level=1)
        crc = zlib.crc32(comp) & 0xFFFFFFFF
        self._frame_nums.add(fnum)
        self._frames.append((fnum, comp, crc, dict(stats or {}), dtype_tag))

    def finalize(self, *, publish=True):
        self.meta["frames"] = [f[0] for f in self._frames]
        self.meta["frame_stats"] = {str(f[0]): f[3] for f in self._frames}
        self.meta["frame_dtypes"] = {str(f[0]): f[4] for f in self._frames}
        self.meta["pressure_unit"] = "Pa"
        hdr_json = json.dumps(self.meta, sort_keys=True, separators=(",", ":")).encode("utf-8")
        n_frames = len(self._frames)
        table_offset = _HDR_SIZE + len(hdr_json)
        data_offset = table_offset + n_frames * _IDX_SIZE

        index_chunks = []
        cursor = data_offset
        for fnum, comp, crc, _st, _dt in self._frames:
            index_chunks.append(struct.pack(_IDX_FMT, fnum, cursor, len(comp), crc))
            cursor += len(comp)

        tmp_path = self.path.with_name(f".air-{uuid.uuid4().hex}.tmp")
        try:
            with open(tmp_path, "xb") as fp:
                fp.write(struct.pack(_HDR_FMT, MAGIC, 1, len(hdr_json), n_frames))
                fp.write(hdr_json)
                for ic in index_chunks:
                    fp.write(ic)
                for _fnum, comp, _crc, _st, _dt in self._frames:
                    fp.write(comp)
                fp.flush()
                os.fsync(fp.fileno())
            n_bytes = int(tmp_path.stat().st_size)
            if publish:
                verify_safe_cache_destination(self.path)
                os.replace(tmp_path, self.path)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

        committed_flag = [bool(publish)]

        def _commit(after_replace=None):
            if not committed_flag[0]:
                atomic_publish_staged_file(tmp_path, self.path, after_replace=after_replace, keep_rollback=False)
                committed_flag[0] = True
            elif callable(after_replace):
                after_replace()
            return str(self.path)

        def _abort():
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        return {
            "path": str(self.path),
            "tmp_path": (None if publish else str(tmp_path)),
            "published": bool(publish),
            "frame_count": n_frames,
            "bytes": n_bytes,
            "recipe_digest": self.meta["recipe_digest"],
            "commit": _commit,
            "abort": _abort,
        }


def inspect_airflow_cache(path, *, expected_recipe_digest=None):
    """Read AGAF header & frame index without NumPy and without decompressing frame payloads."""
    p = Path(path)
    if not p.is_file():
        raise AirflowCacheError(f"Airflow cache not found: {p}")
    try:
        size = p.stat().st_size
    except OSError as exc:
        raise AirflowCacheError(f"Cannot stat airflow cache {p}: {exc}") from exc
    if size < _HDR_SIZE:
        raise AirflowCacheError(f"Truncated airflow cache header: {p}")
    try:
        with open(p, "rb") as fp:
            raw_hdr = fp.read(_HDR_SIZE)
            magic, ver, hlen, n_frames = struct.unpack(_HDR_FMT, raw_hdr)
            if magic != MAGIC or ver != 1:
                raise AirflowCacheError(f"Invalid airflow cache magic/version in {p}")
            if _HDR_SIZE + hlen + n_frames * _IDX_SIZE > size:
                raise AirflowCacheError(f"Corrupt airflow cache index table in {p}")
            meta = json.loads(fp.read(hlen).decode("utf-8"))
            if not isinstance(meta, dict):
                raise AirflowCacheError(f"Invalid airflow cache metadata object in {p}")
            nx, ny, nz = int(meta.get("nx", 0)), int(meta.get("ny", 0)), int(meta.get("nz", 0))
            dx = float(meta.get("dx", 0.0))
            fps_m = float(meta.get("fps", 24.0))
            dmin = meta.get("domain_min")
            if (
                nx < 1 or ny < 1 or nz < 1 or nx > 160 or ny > 160 or nz > 160
                or (nx * ny * nz) > 2097152
                or not math.isfinite(dx) or dx <= 0.0
                or not math.isfinite(fps_m) or fps_m <= 0.0
                or not isinstance(dmin, list) or len(dmin) != 3
                or not all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in dmin)
            ):
                raise AirflowCacheError(f"Invalid airflow cache grid metadata in {p}")
            index = {}
            for _ in range(n_frames):
                fnum, off, plen, crc = struct.unpack(_IDX_FMT, fp.read(_IDX_SIZE))
                if off < _HDR_SIZE + hlen + n_frames * _IDX_SIZE or off + plen > size:
                    raise AirflowCacheError(f"Frame {fnum} payload out of bounds in {p}")
                if int(fnum) in index:
                    raise AirflowCacheError(f"Duplicate frame index {fnum} in {p}")
                index[int(fnum)] = (int(off), int(plen), int(crc))
    except AirflowCacheError:
        raise
    except (OSError, ValueError, TypeError, struct.error, UnicodeDecodeError) as exc:
        raise AirflowCacheError(f"Corrupt airflow cache {p}: {exc}") from exc
    if expected_recipe_digest:
        actual = str(meta.get("recipe_digest") or "")
        if not actual or actual != str(expected_recipe_digest):
            raise AirflowCacheError(
                f"Airflow cache recipe digest mismatch in {p} (cached={actual[:12] or 'missing'}, expected={str(expected_recipe_digest)[:12]})"
            )
    return {"meta": meta, "index": index, "bytes": int(size), "path": str(p.resolve())}


def read_airflow_cache_frame(path, frame_num, *, expected_recipe_digest=None, strict_frame=False):
    """Seek and decode a single airflow frame with CRC32 & finiteness verification."""
    import numpy as np

    info = inspect_airflow_cache(path, expected_recipe_digest=expected_recipe_digest)
    meta = info["meta"]
    index = info["index"]
    if not index:
        raise AirflowCacheError(f"Airflow cache {path} contains 0 frames")
    requested = int(frame_num)
    target = requested
    if target not in index:
        if strict_frame:
            raise AirflowCacheError(
                f"Airflow cache {path} does not contain frame {requested} (available: {sorted(index.keys())[:8]})"
            )
        avail = sorted(index.keys())
        target = min(avail, key=lambda k: abs(k - target))
    off, plen, expected_crc = index[target]
    try:
        with open(path, "rb") as fp:
            fp.seek(off)
            comp = fp.read(plen)
    except OSError as exc:
        raise AirflowCacheError(f"Failed reading airflow cache frame {target} from {path}: {exc}") from exc
    if len(comp) != plen or (zlib.crc32(comp) & 0xFFFFFFFF) != expected_crc:
        raise AirflowCacheError(f"CRC mismatch decoding airflow frame {target} in {path}")
    try:
        raw = zlib.decompress(comp)
    except zlib.error as exc:
        raise AirflowCacheError(f"Zlib decompress failed for airflow frame {target} in {path}: {exc}") from exc
    nx, ny, nz = int(meta["nx"]), int(meta["ny"]), int(meta["nz"])
    n3 = nx * ny * nz
    dtypes_map = meta.get("frame_dtypes") if isinstance(meta.get("frame_dtypes"), dict) else {}
    dtag = str(dtypes_map.get(str(target)) or "f2")
    elem_bytes = 4 if dtag == "f4" else 2
    np_dt = "<f4" if dtag == "f4" else "<f2"
    v_bytes = n3 * 3 * elem_bytes
    p_bytes = n3 * elem_bytes
    s_bytes = n3
    if len(raw) != v_bytes + p_bytes + s_bytes:
        raise AirflowCacheError(f"Unexpected payload size for frame {target} in {path}")
    vel = np.frombuffer(raw, dtype=np_dt, count=n3 * 3, offset=0).astype(np.float32).reshape(nz, ny, nx, 3)
    press = np.frombuffer(raw, dtype=np_dt, count=n3, offset=v_bytes).astype(np.float32).reshape(nz, ny, nx)
    solid = np.frombuffer(raw, dtype=np.uint8, count=n3, offset=v_bytes + p_bytes).reshape(nz, ny, nx).copy()
    if not np.all(np.isfinite(vel)) or not np.all(np.isfinite(press)):
        raise AirflowCacheError(f"Decoded non-finite airflow values at frame {target} in {path}")
    return {
        "frame": target,
        "requested_frame": requested,
        "frame_substituted": bool(target != requested),
        "storage_dtype": dtag,
        "meta": meta,
        "vel": vel,
        "pressure": press,
        "solid": solid,
    }


def restore_previous_file(dst_path, prev_token):
    """Consume the recovery file only if replacement succeeds."""
    if not isinstance(prev_token, Path):
        raise AirflowCacheError(f"Missing airflow rollback token for {dst_path}")
    try:
        os.replace(prev_token, dst_path)
    except OSError as err:
        raise AirflowCacheError(f"Failed restoring {dst_path}: {err}. Recovery file: {prev_token}") from err


def cleanup_rollback_token(prev_token):
    """Dispose of old bytes only after the transaction commits."""
    if isinstance(prev_token, Path):
        try:
            prev_token.unlink(missing_ok=True)
        except OSError as err:
            import logging
            logging.getLogger(__name__).warning("Could not remove committed airflow backup %s: %s", prev_token, err)


def _file_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) if info else None


def atomic_publish_staged_file(tmp_path, dst_path, *, after_replace=None, keep_rollback=True):
    """Stage on the destination volume, retain the previous file through metadata and graph commit."""
    import shutil

    source, dst = Path(tmp_path), Path(dst_path)
    if not source.is_file() or source.is_symlink() or source.resolve() == dst.resolve():
        raise AirflowCacheError(f"Invalid or missing staged airflow cache: {source}")
    original = verify_safe_cache_destination(dst)
    if original and source.samefile(dst):
        raise AirflowCacheError("The staged file and airflow destination are the same file")
    verify_safe_cache_destination(source)
    dst.parent.mkdir(parents=True, exist_ok=True)
    stage = dst.with_name(f".air-{uuid.uuid4().hex}.tmp")
    backup = dst.with_name(f".air-{uuid.uuid4().hex}.bak") if original else None
    copied = False
    replaced = False
    try:
        try:
            os.replace(source, stage)
        except OSError:
            shutil.copyfile(source, stage)
            copied = True
        if backup:
            try:
                os.link(dst, backup)
            except OSError:
                shutil.copyfile(dst, backup)
        if _file_identity(verify_safe_cache_destination(dst)) != _file_identity(original):
            raise AirflowCacheError(f"Airflow destination changed during publication: {dst}")
        os.replace(stage, dst)
        replaced = True
        if after_replace is not None:
            after_replace()
        if copied:
            source.unlink(missing_ok=True)
    except Exception as exc:
        if replaced:
            try:
                if backup:
                    restore_previous_file(dst, backup)
                else:
                    dst.unlink(missing_ok=True)
            except Exception as err:
                raise AirflowCacheError(f"Airflow publication failed ({exc}) and rollback failed ({err})") from exc
        else:
            cleanup_rollback_token(stage)
            cleanup_rollback_token(backup)
        raise
    if not keep_rollback:
        cleanup_rollback_token(backup)
        backup = None
    return original is not None, backup
