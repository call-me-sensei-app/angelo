# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""HTTP route handlers for v3.2.0 CAS chunk delta sync, Frame Store, and zero-Blender NLE conform."""

from __future__ import annotations

import math
from pathlib import Path
import secrets
import threading
import urllib.parse

from . import cas_chunk_sync, video_conform, video_conform_ffmpeg as vff

_ALLOWED_UPLOAD_EXTS = frozenset({
    ".blend", ".fbx", ".glb", ".gltf", ".usd", ".usdc", ".usda", ".usdz",
    ".obj", ".abc", ".stl", ".ply", ".step", ".stp", ".iges", ".igs", ".dxf", ".dwg", ".3dm", ".ifc",
    ".vrm", ".vrma",
})
_FRAME_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".exr", ".tif", ".tiff"})
_VIDEO_EXTS = frozenset({".mp4", ".mov", ".mkv", ".webm"})
_AUDIO_EXTS = frozenset({".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"})
_DENIED_INTERNAL_TOP = frozenset({"_uploads", "_cas_chunks", "_frame_store"})
_MAX_CONFORM_PROJECT_LEN = 64
_MAX_CONFORM_SHOTS = 256
_MAX_CONFORM_FRAMES = 10000
_MAX_CONFORM_AUDIO_TRACKS = 32
_CONFORM_SEM = threading.Semaphore(4)


def _clean_project_name(raw):
    clean = "".join(ch for ch in str(raw or "default").strip() if ch.isascii() and (ch.isalnum() or ch in {"-", "_"}))
    clean = clean.lstrip("-_")
    return (clean[:_MAX_CONFORM_PROJECT_LEN] or "default")


def _clean_output_name(raw, *, codec="h264"):
    ext = ".mov" if vff.normalize_codec(codec) == "prores" else ".mp4"
    text = str(raw or "master").strip()
    if any(ch in text for ch in ("\x00", "\r", "\n", "/", "\\")):
        raise ValueError("Invalid conform output_name")
    base = Path(text).name
    stem = Path(base).stem if Path(base).suffix.lower() in {".mp4", ".mov"} else base
    clean = "".join(ch for ch in stem if ch.isascii() and (ch.isalnum() or ch in {"-", "_"}))
    clean = clean.lstrip(".-_")[:64]
    return f"{clean or 'master'}{ext}"


def _has_symlink_component(root_resolved, target_resolved):
    rel = target_resolved.relative_to(root_resolved)
    cur = root_resolved
    for seg in rel.parts:
        cur = cur / seg
        if cur.is_symlink() or getattr(cur, "is_junction", lambda: False)():
            return True
    return False


def _is_denied_internal(ws_root, target_resolved):
    try:
        rel = target_resolved.relative_to(ws_root)
    except ValueError:
        return False
    parts = rel.parts
    if not parts:
        return True
    if parts[0] in _DENIED_INTERNAL_TOP:
        return True
    if parts[0] == "_conform" and len(parts) >= 3 and parts[2] == "history":
        return True
    return False


def _path_allowed_for_read(path_str, allowed_roots, *, allowed_exts, ws_root):
    if not isinstance(path_str, str) or not path_str.strip():
        return None
    if any(ch in path_str for ch in ("\x00", "\r", "\n")):
        return None
    raw_p = Path(path_str)
    if not raw_p.is_absolute():
        return None
    try:
        resolved = raw_p.resolve()
    except (OSError, ValueError):
        return None
    if not resolved.is_file() or resolved.is_symlink():
        return None
    if resolved.suffix.lower() not in allowed_exts:
        return None
    if _is_denied_internal(ws_root, resolved):
        return None
    for root in allowed_roots:
        try:
            r = Path(root).resolve()
            if not resolved.is_relative_to(r):
                continue
            if _has_symlink_component(r, resolved):
                return None
            # Also reject if the caller supplied a symlink path pointing back inside the same root.
            for base in (Path(root), r):
                try:
                    raw_rel = raw_p.relative_to(base)
                except ValueError:
                    continue
                cur = base
                for seg in raw_rel.parts:
                    cur = cur / seg
                    if cur.is_symlink() or getattr(cur, "is_junction", lambda: False)():
                        return None
            return resolved
        except (OSError, ValueError):
            continue
    return None


def _confine_timeline_paths(timeline, allowed_roots, *, ws_root):
    """Verify every media input path and parameter bound in ``timeline``."""
    if not isinstance(timeline, dict):
        raise ValueError("timeline must be a JSON object")
    raw_w = 1280 if timeline.get("width") is None else timeline.get("width")
    raw_h = 720 if timeline.get("height") is None else timeline.get("height")
    raw_fps = 24 if timeline.get("fps") is None else timeline.get("fps")
    if isinstance(raw_w, bool) or isinstance(raw_h, bool) or isinstance(raw_fps, bool):
        raise ValueError("timeline width, height, and fps must be numeric")
    w, h = int(raw_w), int(raw_h)
    fps = float(raw_fps)
    if w < 16 or h < 16 or w > 4096 or h > 4096 or (w % 2) != 0 or (h % 2) != 0:
        raise ValueError("timeline width/height must be even integers in [16, 4096]")
    if not math.isfinite(fps) or fps <= 0.0 or fps > 120.0:
        raise ValueError("timeline fps must be finite and in (0, 120]")

    raw_shots = timeline.get("video_shots")
    if not isinstance(raw_shots, list) or not raw_shots:
        raise ValueError("timeline requires a non-empty video_shots list")
    if len(raw_shots) > _MAX_CONFORM_SHOTS:
        raise ValueError(f"timeline exceeds maximum {_MAX_CONFORM_SHOTS} video_shots")

    out = dict(timeline)
    out["width"] = w
    out["height"] = h
    out["fps"] = fps
    shots_out = []
    total_frames = 0
    for shot in raw_shots:
        if not isinstance(shot, dict):
            raise ValueError("Each video_shots entry must be an object")
        s_copy = dict(shot)
        if s_copy.get("frames") is not None:
            frames = s_copy["frames"]
            if not isinstance(frames, list) or not frames:
                raise ValueError("video_shots.frames must be a non-empty list")
            total_frames += len(frames)
            if total_frames > _MAX_CONFORM_FRAMES:
                raise ValueError(f"timeline exceeds maximum {_MAX_CONFORM_FRAMES} total frames")
            checked_frames = []
            for fp in frames:
                ok_p = _path_allowed_for_read(fp, allowed_roots, allowed_exts=_FRAME_EXTS, ws_root=ws_root)
                if ok_p is None:
                    raise PermissionError(f"Refused frame path outside allowed server roots: {fp!r}")
                checked_frames.append(str(ok_p))
            s_copy["frames"] = checked_frames
        elif s_copy.get("source"):
            ok_p = _path_allowed_for_read(s_copy["source"], allowed_roots, allowed_exts=_VIDEO_EXTS, ws_root=ws_root)
            if ok_p is None:
                raise PermissionError(f"Refused video source outside allowed server roots: {s_copy['source']!r}")
            s_copy["source"] = str(ok_p)
        else:
            raise ValueError("Each video_shots entry requires 'source' or 'frames'")
        shots_out.append(s_copy)
    out["video_shots"] = shots_out

    raw_audio = timeline.get("audio_tracks") or []
    if not isinstance(raw_audio, list):
        raise ValueError("audio_tracks must be a list")
    if len(raw_audio) > _MAX_CONFORM_AUDIO_TRACKS:
        raise ValueError(f"timeline exceeds maximum {_MAX_CONFORM_AUDIO_TRACKS} audio_tracks")
    audio_out = []
    for tr in raw_audio:
        if not isinstance(tr, dict) or not tr.get("source"):
            raise ValueError("Each audio_tracks entry requires 'source'")
        ok_p = _path_allowed_for_read(tr["source"], allowed_roots, allowed_exts=_AUDIO_EXTS, ws_root=ws_root)
        if ok_p is None:
            raise PermissionError(f"Refused audio source outside allowed server roots: {tr['source']!r}")
        t_copy = dict(tr)
        t_copy["source"] = str(ok_p)
        audio_out.append(t_copy)
    out["audio_tracks"] = audio_out
    return out


def handle_cas_missing(handler):
    """POST /v1/cas/missing: report which chunk SHA-256 hashes the server still needs."""
    body = handler._read_json_body()
    if body is None:
        return
    hashes = body.get("hashes")
    if not isinstance(hashes, list) or len(hashes) > cas_chunk_sync.MAX_MANIFEST_CHUNKS:
        handler._send_json(400, {"ok": False, "error": "hashes must be a bounded list", "error_code": "BAD_REQUEST"})
        return
    try:
        missing = handler.server.cas_store.missing_hashes(hashes)
    except ValueError as exc:
        handler._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
        return
    total = len({str(h).strip().lower() for h in hashes})
    handler._send_json(200, {
        "ok": True,
        "missing": missing,
        "missing_count": len(missing),
        "present_count": max(0, total - len(missing)),
        "total_count": total,
    })


def handle_cas_put_chunk(handler, sha256_hex):
    """PUT /v1/cas/chunks/<sha256>: store one SHA-256 verified chunk (optional zlib wire encoding)."""
    try:
        clean_hash = cas_chunk_sync.validate_sha256(sha256_hex)
    except ValueError as exc:
        handler._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"}, close=True)
        return
    if (handler.headers.get("Transfer-Encoding") or "").strip():
        handler._send_json(411, {"ok": False, "error": "Chunked Transfer-Encoding requires Content-Length", "error_code": "LENGTH_REQUIRED"}, close=True)
        return
    try:
        clen = int(handler.headers.get("Content-Length", "0"))
    except ValueError:
        handler._send_json(400, {"ok": False, "error": "Invalid Content-Length", "error_code": "BAD_REQUEST"}, close=True)
        return
    if clen <= 0:
        handler._send_json(400, {"ok": False, "error": "Chunk payload must be non-empty", "error_code": "BAD_REQUEST"}, close=True)
        return
    if clen > cas_chunk_sync.MAX_CHUNK_BYTES + 1024:
        handler._send_json(413, {"ok": False, "error": "Chunk payload exceeds limit", "error_code": "PAYLOAD_TOO_LARGE"}, close=True)
        return
    raw = handler.rfile.read(clen)
    if len(raw) != clen:
        handler._send_json(400, {"ok": False, "error": "Truncated chunk body", "error_code": "BAD_REQUEST"}, close=True)
        return
    compressed = str(handler.headers.get("X-Angelo-Chunk-Encoding") or "").strip().lower() == "zlib"
    try:
        _dest, sz = handler.server.cas_store.put_chunk(clean_hash, raw, compressed=compressed)
    except cas_chunk_sync.PayloadTooLargeError as exc:
        handler._send_json(413, {"ok": False, "error": str(exc), "error_code": "PAYLOAD_TOO_LARGE"}, close=True)
        return
    except ValueError as exc:
        handler._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
        return
    handler._send_json(201, {"ok": True, "sha256": clean_hash, "bytes": int(sz)})


def handle_cas_assemble(handler):
    """POST /v1/cas/assemble: reassemble uploaded chunks into confined workspace/_uploads."""
    body = handler._read_json_body()
    if body is None:
        return
    manifest = body.get("manifest") if isinstance(body.get("manifest"), dict) else body
    raw_ext = str(manifest.get("ext") or ".blend").strip().lower()
    if raw_ext not in _ALLOWED_UPLOAD_EXTS:
        raw_ext = ".blend"
    handler._sweep_uploads()
    uid = secrets.token_hex(16)
    uploads_root = handler._uploads_root()
    dest = (uploads_root / f"{uid}{raw_ext}").resolve()
    if not dest.is_relative_to(uploads_root):
        handler._send_json(400, {"ok": False, "error": "Invalid upload destination", "error_code": "BAD_REQUEST"})
        return
    max_bytes = getattr(handler.server, "max_upload_bytes", cas_chunk_sync.DEFAULT_MAX_ASSEMBLED_BYTES)
    try:
        info = handler.server.cas_store.assemble_file(manifest, dest, max_bytes=max_bytes)
    except cas_chunk_sync.PayloadTooLargeError as exc:
        handler._send_json(413, {"ok": False, "error": str(exc), "error_code": "PAYLOAD_TOO_LARGE"})
        return
    except FileNotFoundError as exc:
        handler._send_json(409, {"ok": False, "error": str(exc), "error_code": "MISSING_CHUNKS"})
        return
    except (ValueError, TypeError) as exc:
        handler._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
        return
    handler._sweep_uploads()
    handler._send_json(201, {
        "ok": True,
        "upload_id": f"{uid}{raw_ext}",
        "sha256": info["sha256"],
        "bytes": info["bytes"],
        "chunks": info["chunks"],
    })


def handle_frame_store_stats(handler):
    handler._send_json(200, {"ok": True, "frame_store": handler.server.frame_store.stats()})


def handle_frame_store_clear(handler):
    if (handler.headers.get("Transfer-Encoding") or "").strip():
        handler._send_json(411, {"ok": False, "error": "Chunked Transfer-Encoding requires Content-Length", "error_code": "LENGTH_REQUIRED"}, close=True)
        return
    try:
        clen = int(handler.headers.get("Content-Length", "0"))
    except ValueError:
        clen = 0
    close_conn = clen < 0 or clen > 4096
    if 0 < clen <= 4096:
        handler.rfile.read(clen)
    res = handler.server.frame_store.clear()
    handler._send_json(200, {"ok": True, **res}, close=close_conn)


def _get_conform_engine(server, proj_dir):
    engines = getattr(server, "_conform_engines", None)
    lock = getattr(server, "_conform_lock", None)
    key = str(proj_dir)
    if engines is not None and lock is not None:
        with lock:
            eng = engines.get(key)
            if eng is None:
                eng = video_conform.IncrementalConformEngine(proj_dir)
                engines[key] = eng
            return eng
    return video_conform.IncrementalConformEngine(proj_dir)


def handle_conform_post(handler):
    """POST /v1/conform: zero-Blender incremental NLE conform & audio mastering."""
    body = handler._read_json_body()
    if body is None:
        return
    project = _clean_project_name(body.get("project") or "default")
    timeline = body.get("timeline")
    ws_root = Path(handler.server.pool.workspace_root).resolve()
    allowed_roots = [ws_root, *(getattr(handler.server.pool, "allowed_input_roots", ()) or ())]
    try:
        confined_tl = _confine_timeline_paths(timeline, allowed_roots, ws_root=ws_root)
        out_name = _clean_output_name(
            body.get("output_name") or "master.mp4",
            codec=confined_tl.get("codec") or "h264",
        )
    except PermissionError as exc:
        handler._send_json(403, {"ok": False, "error": str(exc), "error_code": "FORBIDDEN"})
        return
    except (ValueError, TypeError) as exc:
        handler._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
        return
    proj_dir = (ws_root / "_conform" / project).resolve()
    if not proj_dir.is_relative_to(ws_root):
        handler._send_json(400, {"ok": False, "error": "Invalid conform project", "error_code": "BAD_REQUEST"})
        return
    dest_mp4 = (proj_dir / "out" / out_name).resolve()
    if not dest_mp4.is_relative_to(proj_dir / "out"):
        handler._send_json(400, {"ok": False, "error": "Invalid conform output name", "error_code": "BAD_REQUEST"})
        return
    if not _CONFORM_SEM.acquire(timeout=5.0):
        handler._send_json(503, {"ok": False, "error": "Conform queue busy; retry shortly", "error_code": "CONFORM_BUSY"})
        return
    try:
        engine = _get_conform_engine(handler.server, proj_dir)
        res = engine.conform(
            confined_tl,
            dest_mp4,
            commit=bool(body.get("commit", True)),
            message=str(body.get("message") or ""),
            bookmark=str(body.get("bookmark") or ""),
        )
    except ValueError as exc:
        handler._send_json(400, {"ok": False, "error": str(exc), "error_code": "BAD_REQUEST"})
        return
    except Exception as exc:  # noqa: BLE001
        handler._send_json(500, {"ok": False, "error": str(exc), "error_code": "CONFORM_FAILED"})
        return
    finally:
        _CONFORM_SEM.release()
    q_proj = urllib.parse.quote(project, safe="")
    q_name = urllib.parse.quote(out_name, safe="")
    res = dict(res, project=project, download_url=f"/v1/conform/{q_proj}/files/{q_name}")
    handler._send_json(200, res)


def handle_conform_file_get(handler, project_raw, filename):
    """GET /v1/conform/<project>/files/<name>: download a conformed master video."""
    project = _clean_project_name(project_raw)
    ws_root = Path(handler.server.pool.workspace_root).resolve()
    out_dir = (ws_root / "_conform" / project / "out").resolve()
    if not out_dir.is_relative_to(ws_root) or not out_dir.is_dir():
        handler._send_json(404, {"ok": False, "error": "Conform artifact not found", "error_code": "NOT_FOUND"})
        return
    handler._serve_confined_file(out_dir, filename)
