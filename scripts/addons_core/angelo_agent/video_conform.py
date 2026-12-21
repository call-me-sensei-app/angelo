# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-Blender Incremental NLE Conform, Audio Mastering & CAS Timeline History (v3.2.0)."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib, json, math, os, re, shutil, tempfile, threading, time  # noqa: E401
from pathlib import Path

from . import shared_replace, video_conform_ffmpeg as ff

SCHEMA_VERSION = "angelo-conform:v1"
DEFAULT_MAX_CAS_BYTES = 4 * 1024 * 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_PROJECT_LOCKS_GUARD = threading.Lock()
_PROJECT_LOCKS = {}  # resolved str(project_dir) -> threading.RLock

_DIGEST_CACHE_LOCK = threading.Lock()
_DIGEST_CACHE = OrderedDict()  # (resolved_path_str, size, mtime_ns) -> sha256_hex
_MAX_DIGEST_CACHE = 4096


def _project_lock(project_dir):
    key = str(Path(project_dir).resolve())
    with _PROJECT_LOCKS_GUARD:
        lk = _PROJECT_LOCKS.get(key)
        if lk is None:
            lk = threading.RLock()
            _PROJECT_LOCKS[key] = lk
        return lk


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path, chunk_size=1024 * 1024):
    resolved = Path(path).resolve()
    st = resolved.stat()
    cache_key = (str(resolved), st.st_size, st.st_mtime_ns)
    with _DIGEST_CACHE_LOCK:
        hit = _DIGEST_CACHE.get(cache_key)
        if hit is not None:
            _DIGEST_CACHE.move_to_end(cache_key)
            return hit
    h = hashlib.sha256()
    with shared_replace.open_file(resolved, nofollow=True) as fh:
        while True:
            buf = fh.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    digest = h.hexdigest()
    with _DIGEST_CACHE_LOCK:
        _DIGEST_CACHE[cache_key] = digest
        _DIGEST_CACHE.move_to_end(cache_key)
        while len(_DIGEST_CACHE) > _MAX_DIGEST_CACHE:
            _DIGEST_CACHE.popitem(last=False)
    return digest


def _hash_files_parallel(paths):
    resolved = [Path(p).resolve() for p in paths]
    if len(resolved) <= 4:
        return [_sha256_file(p) for p in resolved]
    with ThreadPoolExecutor(max_workers=min(8, len(resolved)), thread_name_prefix="angelo-hash") as pool:
        return list(pool.map(_sha256_file, resolved))


def _atomic_write_json(path, obj):
    dest = Path(path).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_cfg_", dir=str(dest.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, sort_keys=True, separators=(",", ":"))
        shared_replace.replace(tmp, dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _atomic_copy_to(src, dest):
    dest_p = Path(dest).resolve()
    dest_p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_mux_", suffix=dest_p.suffix or ".mp4", dir=str(dest_p.parent))
    os.close(fd)
    tmp_out = Path(tmp_name)
    try:
        with shared_replace.open_file(src, nofollow=True) as sfh, open(tmp_out, "wb") as dfh:
            shutil.copyfileobj(sfh, dfh, 1024 * 1024)
        shared_replace.replace(tmp_out, dest_p)
    except Exception:
        tmp_out.unlink(missing_ok=True)
        raise
    return str(dest_p)


def _canonical_json_bytes(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _norm_opt_float(val):
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"Expected numeric value, got {type(val).__name__}")
    f = float(val)
    if not math.isfinite(f):
        raise ValueError("Numeric timeline parameter must be finite")
    return round(f, 6)


def _valid_commit_id(cid):
    return bool(isinstance(cid, str) and _SHA256_RE.match(cid))


class IncrementalConformEngine:
    """Content-addressed zero-Blender video conform & timeline history store."""

    def __init__(self, project_dir, *, ffmpeg_bin=None, ffprobe_bin=None, allow_hw=None, max_cas_bytes=None):
        self.project_dir = Path(project_dir).resolve()
        self.cas_dir = self.project_dir / "cas"
        self.video_cas = self.cas_dir / "video"
        self.audio_cas = self.cas_dir / "audio"
        self.mux_cas = self.cas_dir / "mux"
        self.history_dir = self.project_dir / "history"
        self.commits_dir = self.history_dir / "commits"
        self.refs_path = self.history_dir / "refs.json"
        self.ffmpeg_bin = ffmpeg_bin or ff.find_ffmpeg_binary("ffmpeg")
        self.ffprobe_bin = ffprobe_bin or ff.find_ffmpeg_binary("ffprobe")
        self.allow_hw = allow_hw
        if max_cas_bytes is None:
            env_mb = os.environ.get("ANGELO_CONFORM_MAX_MB", "").strip()
            try:
                max_cas_bytes = int(float(env_mb) * 1024 * 1024) if env_mb else DEFAULT_MAX_CAS_BYTES
            except ValueError:
                max_cas_bytes = DEFAULT_MAX_CAS_BYTES
        self.max_cas_bytes = max(64 * 1024 * 1024, int(max_cas_bytes))
        self._lock = _project_lock(self.project_dir)
        for d in (self.video_cas, self.audio_cas, self.mux_cas, self.commits_dir):
            d.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                self.project_dir.chmod(0o700)
            except OSError:
                pass

    def _read_refs(self):
        base = {"head": "", "undo_stack": [], "redo_stack": [], "bookmarks": {}}
        if not self.refs_path.is_file():
            return base
        try:
            data = json.loads(shared_replace.read_text(self.refs_path, encoding="utf-8"))
            if isinstance(data, dict):
                return {**base, **data}
        except (OSError, ValueError):
            pass
        return base

    def _write_refs(self, refs):
        _atomic_write_json(self.refs_path, refs)

    def commit_timeline(self, timeline, *, message="", bookmark=""):
        """Store an immutable content-addressed timeline snapshot and advance HEAD."""
        if not isinstance(timeline, dict):
            raise ValueError("Timeline must be a dict")
        with self._lock:
            refs = self._read_refs()
            parent = refs.get("head") or ""
            record = {"schema": SCHEMA_VERSION, "parent": parent, "message": str(message or ""), "timeline": timeline}
            cid = _sha256_bytes(_canonical_json_bytes(record))
            cpath = self.commits_dir / f"{cid}.json"
            if not cpath.is_file():
                _atomic_write_json(cpath, record)
            if parent and parent != cid:
                refs["undo_stack"].append(parent)
                refs["undo_stack"] = refs["undo_stack"][-128:]
            if cid != parent:
                refs["redo_stack"] = []
            refs["head"] = cid
            if bookmark:
                refs["bookmarks"][str(bookmark).strip()] = cid
            self._write_refs(refs)
            return {"commit_id": cid, "bytes": cpath.stat().st_size, "parent": parent, "bookmark": bookmark or ""}

    def bookmark(self, name, commit_id=None):
        """Pin a human-readable bookmark name to HEAD or ``commit_id``."""
        clean = str(name or "").strip()
        if not clean:
            raise ValueError("Bookmark name must be non-empty")
        with self._lock:
            refs = self._read_refs()
            target = str(commit_id or refs.get("head") or "").strip().lower()
            if not _valid_commit_id(target) or not (self.commits_dir / f"{target}.json").is_file():
                raise ValueError(f"Unknown commit_id for bookmark: {target!r}")
            refs["bookmarks"][clean] = target
            self._write_refs(refs)
            return {"bookmark": clean, "commit_id": target}

    def get_timeline(self, ref=None):
        """Load a timeline dict by HEAD (None), bookmark name, or commit SHA-256."""
        with self._lock:
            refs = self._read_refs()
            cid = str(ref or refs.get("head") or "").strip()
            if cid in refs.get("bookmarks", {}):
                cid = str(refs["bookmarks"][cid]).strip().lower()
            else:
                cid = cid.lower()
            if not _valid_commit_id(cid):
                raise KeyError(f"Timeline ref not found: {ref!r}")
            cpath = self.commits_dir / f"{cid}.json"
            if not cpath.is_file():
                raise KeyError(f"Timeline ref not found: {ref!r}")
            rec = json.loads(shared_replace.read_text(cpath, encoding="utf-8"))
            return rec.get("timeline")

    def undo(self):
        with self._lock:
            refs = self._read_refs()
            stack = refs.get("undo_stack") or []
            if not stack:
                return None
            prev = stack.pop()
            if refs.get("head"):
                refs.setdefault("redo_stack", []).append(refs["head"])
            refs["head"] = prev
            self._write_refs(refs)
            return {"commit_id": prev, "timeline": self.get_timeline(prev)}

    def redo(self):
        with self._lock:
            refs = self._read_refs()
            stack = refs.get("redo_stack") or []
            if not stack:
                return None
            nxt = stack.pop()
            if refs.get("head"):
                refs.setdefault("undo_stack", []).append(refs["head"])
            refs["head"] = nxt
            self._write_refs(refs)
            return {"commit_id": nxt, "timeline": self.get_timeline(nxt)}

    def history_info(self):
        with self._lock:
            refs = self._read_refs()
            commits = list(self.commits_dir.glob("*.json"))
            total_bytes = sum(p.stat().st_size for p in commits if p.is_file())
            if self.refs_path.is_file():
                total_bytes += self.refs_path.stat().st_size
            return {
                "head": refs.get("head", ""), "bookmarks": dict(refs.get("bookmarks", {})),
                "undo_depth": len(refs.get("undo_stack", [])), "redo_depth": len(refs.get("redo_stack", [])),
                "commits": len(commits), "history_bytes": total_bytes,
            }

    def _evict_cas_locked(self, keep_paths):
        keep = {str(Path(p).resolve()) for p in keep_paths if p}
        entries = []
        total = 0
        for bucket in (self.video_cas, self.audio_cas, self.mux_cas):
            try:
                with os.scandir(bucket) as it:
                    for ent in it:
                        if ent.name.startswith(".") or not ent.is_file(follow_symlinks=False):
                            continue
                        try:
                            st = ent.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        total += st.st_size
                        entries.append((st.st_mtime_ns, st.st_size, Path(ent.path)))
            except OSError:
                continue
        if total <= self.max_cas_bytes:
            return
        entries.sort(key=lambda item: item[0])
        for _mt, sz, path in entries:
            if total <= self.max_cas_bytes:
                break
            if str(path.resolve()) in keep:
                continue
            try:
                path.unlink(missing_ok=True)
                total = max(0, total - sz)
            except OSError:
                pass

    def _shot_cache_key(self, shot, *, width, height, fps, codec, crf):
        frames = shot.get("frames")
        if frames:
            frame_digests = _hash_files_parallel(frames)
            src_sig = {"kind": "frames", "digests": frame_digests}
        else:
            src_path = Path(shot["source"]).resolve()
            src_sig = {"kind": "clip", "sha256": _sha256_file(src_path)}
        payload = {
            "schema": SCHEMA_VERSION, "src": src_sig, "width": int(width), "height": int(height),
            "fps": round(float(fps), 4), "codec": ff.normalize_codec(codec), "crf": int(crf),
            "in_s": _norm_opt_float(shot.get("in_s")), "out_s": _norm_opt_float(shot.get("out_s")),
        }
        return _sha256_bytes(_canonical_json_bytes(payload))

    def _audio_cache_key(self, audio_tracks, mastering):
        hashed = [
            {
                "sha256": _sha256_file(Path(tr["source"]).resolve()),
                "start_s": _norm_opt_float(tr.get("start_s", 0.0)),
                "in_s": _norm_opt_float(tr.get("in_s")),
                "out_s": _norm_opt_float(tr.get("out_s")),
                "gain_db": _norm_opt_float(tr.get("gain_db", 0.0)),
            }
            for tr in audio_tracks
        ]
        return _sha256_bytes(_canonical_json_bytes({"schema": SCHEMA_VERSION, "tracks": hashed, "mastering": dict(mastering or {})}))

    def _read_or_probe(self, probe_path, media_path):
        if probe_path.is_file():
            try:
                data = json.loads(shared_replace.read_text(probe_path, encoding="utf-8"))
                if isinstance(data, dict) and data:
                    return data
            except (OSError, ValueError):
                pass
        probe = ff.probe_media(media_path, ffprobe_bin=self.ffprobe_bin)
        if probe:
            try:
                _atomic_write_json(probe_path, probe)
            except OSError:
                pass
        return probe

    def conform(self, timeline, dest_mp4, *, commit=True, message="", bookmark="", shortest_audio=True):
        """Build ``dest_mp4`` incrementally from ``timeline`` with zero-reencode reuse."""
        started = time.monotonic()
        if not isinstance(timeline, dict):
            raise ValueError("Timeline must be a dict")
        shots = list(timeline.get("video_shots") or ())
        if not shots:
            raise ValueError("Timeline requires at least one video_shots entry")
        raw_w = 1280 if timeline.get("width") is None else timeline.get("width")
        raw_h = 720 if timeline.get("height") is None else timeline.get("height")
        raw_fps = 24 if timeline.get("fps") is None else timeline.get("fps")
        width, height, fps, codec = ff._validate_video_params(
            raw_w, raw_h, raw_fps, codec=timeline.get("codec") or "h264", dest_path=dest_mp4,
        )
        raw_crf = 18 if timeline.get("crf") is None else timeline.get("crf")
        if isinstance(raw_crf, bool):
            raise ValueError("crf must be an integer")
        crf = max(0, min(51, int(raw_crf)))
        audio_tracks = list(timeline.get("audio_tracks") or ())
        mastering = dict(timeline.get("mastering") or {})
        target_lufs = float(mastering.get("target_lufs", -14.0))
        true_peak_db = float(mastering.get("true_peak_db", -1.0))
        lra = float(mastering.get("lra", 11.0))
        seg_ext = ".mov" if codec == "prores" else ".mp4"
        expected_pix_fmt = "yuv422p10le" if codec == "prores" else "yuv420p"

        with self._lock:
            video_encodes = 0
            encoder_used = ""
            hw_used = False

            shot_jobs = []
            for idx, shot in enumerate(shots):
                key = self._shot_cache_key(shot, width=width, height=height, fps=fps, codec=codec, crf=crf)
                seg_path = self.video_cas / f"{key}{seg_ext}"
                hit = seg_path.is_file() and seg_path.stat().st_size > 0
                shot_jobs.append((idx, shot, seg_path, hit))

            akey = ""
            am_path = None
            audio_hit = False
            if audio_tracks:
                akey = self._audio_cache_key(
                    audio_tracks,
                    {"target_lufs": round(target_lufs, 3), "true_peak_db": round(true_peak_db, 3), "lra": round(lra, 3)},
                )
                am_path = self.audio_cas / f"{akey}.m4a"
                audio_hit = am_path.is_file() and am_path.stat().st_size > 0

            def _build_shot(shot, seg_path):
                if shot.get("frames"):
                    return ff.encode_image_sequence(
                        shot["frames"], seg_path,
                        width=width, height=height, fps=fps, codec=codec, crf=crf,
                        allow_hw=self.allow_hw, ffmpeg_bin=self.ffmpeg_bin,
                    ), 1
                src_p = Path(shot["source"]).resolve()
                if shot.get("in_s") is None and shot.get("out_s") is None and src_p.suffix.lower() == seg_ext:
                    pr = ff.probe_media(src_p, ffprobe_bin=self.ffprobe_bin)
                    if (
                        ff.normalize_codec(pr.get("video_codec")) == codec
                        and pr.get("width") == width
                        and pr.get("height") == height
                        and pr.get("pix_fmt") == expected_pix_fmt
                        and abs(float(pr.get("fps") or 0.0) - fps) < 0.01
                        and not pr.get("audio_codec")
                    ):
                        ff.concat_video_segments_copy([src_p], seg_path, ffmpeg_bin=self.ffmpeg_bin)
                        return {"path": str(seg_path), "encoder": "stream_copy", "hw_accelerated": False}, 0
                return ff.normalize_video_clip(
                    shot["source"], seg_path,
                    width=width, height=height, fps=fps,
                    in_s=shot.get("in_s"), out_s=shot.get("out_s"),
                    codec=codec, crf=crf, allow_hw=self.allow_hw, ffmpeg_bin=self.ffmpeg_bin,
                ), 1

            # Deduplicate dirty shots by seg_path so identical shots never race on one target file.
            unique_dirty = []
            seen_dirty = set()
            video_cached = 0
            for idx, shot, seg_path, hit in shot_jobs:
                if hit or seg_path in seen_dirty:
                    video_cached += 1
                else:
                    seen_dirty.add(seg_path)
                    unique_dirty.append((idx, shot, seg_path))

            audio_encodes = 0
            audio_cached = bool(audio_tracks and audio_hit)
            audio_master = str(am_path) if audio_cached else ""
            n_tasks = len(unique_dirty) + (1 if (audio_tracks and not audio_hit) else 0)
            if n_tasks > 0:
                with ThreadPoolExecutor(max_workers=min(4, n_tasks), thread_name_prefix="angelo-nle") as pool:
                    shot_futs = [(idx, pool.submit(_build_shot, shot, seg_path)) for idx, shot, seg_path in unique_dirty]
                    audio_fut = (
                        pool.submit(
                            ff.mix_and_master_audio,
                            audio_tracks, am_path,
                            target_lufs=target_lufs, true_peak_db=true_peak_db, lra=lra,
                            ffmpeg_bin=self.ffmpeg_bin,
                        )
                        if (audio_tracks and not audio_hit)
                        else None
                    )
                    for _idx, fut in shot_futs:
                        res, enc_cnt = fut.result()
                        video_encodes += enc_cnt
                        encoder_used = res.get("encoder") or encoder_used
                        hw_used = bool(res.get("hw_accelerated")) or hw_used
                    if audio_fut is not None:
                        audio_master = audio_fut.result()
                        audio_encodes = 1

            segment_paths = [seg_path for _idx, _shot, seg_path, _hit in shot_jobs]
            video_track_key = _sha256_bytes(_canonical_json_bytes([p.name for p in segment_paths]))
            if len(segment_paths) == 1:
                video_only = segment_paths[0]
            else:
                video_only = self.video_cas / f"track_{video_track_key}{seg_ext}"
                if not (video_only.is_file() and video_only.stat().st_size > 0):
                    ff.concat_video_segments_copy(segment_paths, video_only, ffmpeg_bin=self.ffmpeg_bin)

            keep = list(segment_paths) + [video_only]
            if am_path is not None:
                keep.append(am_path)

            if not audio_master:
                out_path = _atomic_copy_to(video_only, dest_mp4)
                probe_path = video_only.with_suffix(".probe.json")
                probe = self._read_or_probe(probe_path, out_path)
                keep.append(probe_path)
            else:
                mux_key = _sha256_bytes(_canonical_json_bytes([video_track_key, akey, bool(shortest_audio)]))
                cached_mux = self.mux_cas / f"{mux_key}{seg_ext}"
                cached_probe_path = self.mux_cas / f"{mux_key}.probe.json"
                if not (cached_mux.is_file() and cached_mux.stat().st_size > 0):
                    ff.mux_video_and_audio_copy(
                        video_only, audio_master, cached_mux,
                        shortest=bool(shortest_audio),
                        ffmpeg_bin=self.ffmpeg_bin,
                    )
                out_path = _atomic_copy_to(cached_mux, dest_mp4)
                probe = self._read_or_probe(cached_probe_path, out_path)
                keep.extend([cached_mux, cached_probe_path])

            self._evict_cas_locked(keep)
            commit_info = self.commit_timeline(timeline, message=message, bookmark=bookmark) if commit else {}

        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        return {
            "ok": True, "output_path": out_path, "elapsed_ms": elapsed_ms,
            "video_shots_total": len(shots), "video_shots_cached": video_cached, "video_encodes": video_encodes,
            "audio_tracks_total": len(audio_tracks), "audio_cached": audio_cached, "audio_encodes": audio_encodes,
            "encoder_used": encoder_used or "stream_copy", "hw_accelerated": hw_used,
            "commit": commit_info, "probe": probe,
        }
