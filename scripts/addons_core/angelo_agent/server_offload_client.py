# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""HTTP client and self-contained scene packager for 1-click desktop offload to ``angelo-server`` (v3.1.0)."""

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from . import cas_chunk_sync, grant_guard, owned_paths, private_roots, server_offload_prefs as prefs, shared_replace
from .server_offload_http import http_open

_AUTO_COMPRESS_THRESHOLD_BYTES = 240 * 1024 * 1024


class OffloadError(RuntimeError):
    """Raised when uploading, submitting, polling, or downloading an offloaded server job fails."""

    def __init__(self, message, *, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def _headers(token, *, content_type="application/json", extra=None):
    hdrs = {"Accept": "application/json"}
    if content_type:
        hdrs["Content-Type"] = content_type
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    if extra:
        hdrs.update(extra)
    return hdrs


def _request_json(url, method="GET", *, body=None, token="", timeout=30.0, extra_headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers=_headers(token, content_type="application/json" if data is not None else None, extra=extra_headers),
        method=method,
    )
    try:
        with http_open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            msg = parsed.get("error") or raw
        except Exception:
            msg = raw or str(exc)
        raise OffloadError(f"Server returned HTTP {exc.code}: {msg}", status_code=exc.code) from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise OffloadError(f"Could not reach angelo-server: {exc}") from exc


def package_scene_for_offload(bpy_mod, dest_blend_path, *, compress=False):
    """Save a self-contained copy of the active .blend without mutating the working file.

    Defaults to uncompressed ``compress=False`` so CAS chunk delta upload can deduplicate on
    Blender 5.3 DNA block boundaries (92-99% fewer uploaded bytes on warm re-runs).
    """
    dest = Path(dest_blend_path).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Track currently packed images so any temporary packing for offload is cleanly reverted after saving.
    previously_packed = set()
    images = getattr(getattr(bpy_mod, "data", None), "images", ()) or ()
    for img in images:
        if getattr(img, "packed_file", None) is not None:
            previously_packed.add(img.name)
    packed_here = False
    try:
        try:
            pack_res = bpy_mod.ops.file.pack_all()
            if isinstance(pack_res, set) and "FINISHED" not in pack_res:
                raise OffloadError(f"Failed to pack external dependencies for offload: {pack_res}")
            packed_here = True
        except AttributeError:
            pass
        res = bpy_mod.ops.wm.save_as_mainfile(
            filepath=str(dest),
            check_existing=False,
            relative_remap=False,
            copy=True,
            compress=bool(compress),
        )
        if isinstance(res, set) and "FINISHED" not in res:
            raise OffloadError(f"Failed to package scene for server offload: {res}")
        if not dest.is_file() or dest.stat().st_size <= 0:
            raise OffloadError("Packaged offload .blend file was not written")
        if not compress and dest.stat().st_size > _AUTO_COMPRESS_THRESHOLD_BYTES:
            res2 = bpy_mod.ops.wm.save_as_mainfile(
                filepath=str(dest),
                check_existing=False,
                relative_remap=False,
                copy=True,
                compress=True,
            )
            if isinstance(res2, set) and "FINISHED" not in res2:
                raise OffloadError(f"Failed to compress large offload .blend: {res2}")
    finally:
        if packed_here:
            for img in images:
                if img.name not in previously_packed and getattr(img, "packed_file", None) is not None:
                    try:
                        img.unpack(method="REMOVE")
                    except Exception:
                        pass
    return dest


def upload_scene_binary(server_url, token, file_path, *, timeout=120.0, allow_insecure_http=False):
    """Stream a binary .blend/.glb file to ``POST /v1/uploads`` without loading it into RAM."""
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    fp = Path(file_path).resolve()
    fsize = fp.stat().st_size
    ext = fp.suffix.lower() or ".blend"
    try:
        with shared_replace.open_file(fp) as fh:
            req = urllib.request.Request(
                f"{origin}/v1/uploads",
                data=fh,
                headers=_headers(
                    token,
                    content_type="application/octet-stream",
                    extra={"X-Angelo-Ext": ext, "Content-Length": str(fsize)},
                ),
                method="POST",
            )
            with http_open(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        uid = str(data.get("upload_id") or "")
        if not uid:
            raise OffloadError("Server did not return an upload_id")
        return uid
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and fsize <= 10 * 1024 * 1024:
            # Backward-compatible fallback for older v3.0.0 servers without /v1/uploads.
            return None
        raise OffloadError(f"Upload failed (HTTP {exc.code}): {exc}", status_code=exc.code) from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise OffloadError(f"Upload failed: {exc}") from exc


def _put_one_cas_chunk(origin, token, fp, h, off, sz, timeout):
    raw = cas_chunk_sync.read_chunk_slice(fp, off, sz)
    wire, is_comp = cas_chunk_sync.compress_chunk(raw)
    extra = {"Content-Length": str(len(wire))}
    if is_comp:
        extra["X-Angelo-Chunk-Encoding"] = "zlib"
    req = urllib.request.Request(
        f"{origin}/v1/cas/chunks/{h}",
        data=wire,
        headers=_headers(token, content_type="application/octet-stream", extra=extra),
        method="PUT",
    )
    try:
        with http_open(req, timeout=timeout) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        raise OffloadError(f"CAS chunk upload failed (HTTP {exc.code}): {exc}", status_code=exc.code) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise OffloadError(f"CAS chunk upload failed: {exc}") from exc
    return sz, len(wire)


def upload_scene_cas_delta(server_url, token, file_path, *, timeout=120.0, allow_insecure_http=False):
    """Upload only missing content-addressed chunks and assemble on ``angelo-server``.

    Returns dict ``{upload_id, total_bytes, uploaded_bytes, wire_bytes, chunks_total,
    chunks_uploaded, dedup_ratio}`` or ``None`` if the server does not support ``/v1/cas/*``.
    """
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    fp = Path(file_path).resolve()
    manifest = cas_chunk_sync.chunk_file_manifest(fp)
    by_hash = {}
    for ch in manifest["chunks"]:
        by_hash.setdefault(ch["sha256"], (ch["offset"], ch["size"]))
    uploaded_bytes = 0
    wire_bytes = 0
    chunks_uploaded = 0

    for attempt in range(2):
        try:
            _st, miss_resp = _request_json(
                f"{origin}/v1/cas/missing",
                method="POST",
                body={"hashes": list(by_hash.keys())},
                token=token,
                timeout=min(30.0, timeout),
            )
        except OffloadError as exc:
            if exc.status_code in {404, 405, 501}:
                return None
            raise
        raw_missing = miss_resp.get("missing") or ()
        missing = list(dict.fromkeys(h for h in raw_missing if h in by_hash))
        if missing:
            workers = min(4, len(missing))
            if workers <= 1:
                for h in missing:
                    off, sz = by_hash[h]
                    u_sz, w_sz = _put_one_cas_chunk(origin, token, fp, h, off, sz, timeout)
                    uploaded_bytes += u_sz
                    wire_bytes += w_sz
                    chunks_uploaded += 1
            else:
                with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="angelo-cas") as pool:
                    futs = [
                        pool.submit(_put_one_cas_chunk, origin, token, fp, h, by_hash[h][0], by_hash[h][1], timeout)
                        for h in missing
                    ]
                    for fut in futs:
                        u_sz, w_sz = fut.result()
                        uploaded_bytes += u_sz
                        wire_bytes += w_sz
                        chunks_uploaded += 1
        try:
            _st, asm = _request_json(
                f"{origin}/v1/cas/assemble",
                method="POST",
                body={"manifest": manifest},
                token=token,
                timeout=max(30.0, timeout),
            )
            break
        except OffloadError as exc:
            if exc.status_code == 409 and attempt == 0:
                continue
            raise

    uid = str(asm.get("upload_id") or "")
    if not uid:
        raise OffloadError("Server did not return upload_id from /v1/cas/assemble")
    total_bytes = max(1, int(manifest["total_bytes"]))
    return {
        "upload_id": uid,
        "total_bytes": int(manifest["total_bytes"]),
        "uploaded_bytes": int(uploaded_bytes),
        "wire_bytes": int(wire_bytes),
        "chunks_total": len(by_hash),
        "chunks_uploaded": int(chunks_uploaded),
        "dedup_ratio": round(max(0.0, 1.0 - (uploaded_bytes / total_bytes)), 4),
    }


def frame_store_stats(server_url, token, *, timeout=15.0, allow_insecure_http=False):
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    _status, snap = _request_json(f"{origin}/v1/frame-store/stats", token=token, timeout=timeout)
    return snap


@grant_guard.entry
def clear_frame_store(server_url, token, *, timeout=15.0, allow_insecure_http=False):
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    _status, snap = _request_json(f"{origin}/v1/frame-store/clear", method="POST", body={}, token=token, timeout=timeout)
    return snap


def conform_timeline_remote(
    server_url, token, timeline, *, project="default", output_name="master.mp4",
    commit=True, message="", bookmark="", timeout=120.0, allow_insecure_http=False,
):
    """Run zero-Blender incremental conform & audio mastering on ``angelo-server``."""
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    _status, snap = _request_json(
        f"{origin}/v1/conform",
        method="POST",
        body={
            "project": str(project),
            "timeline": timeline,
            "output_name": str(output_name),
            "commit": bool(commit),
            "message": str(message or ""),
            "bookmark": str(bookmark or ""),
        },
        token=token,
        timeout=timeout,
    )
    return snap


def submit_job(server_url, token, op, payload, *, scene_file=None, timeout=60.0, allow_insecure_http=False, use_cas=True):
    """Upload optional scene file (via CAS delta sync when supported) and submit ``POST /v1/jobs``."""
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    job_payload = dict(payload or {})
    if scene_file is not None:
        uid = ""
        cas_res = None
        if use_cas:
            cas_res = upload_scene_cas_delta(
                origin, token, scene_file, timeout=max(60.0, timeout), allow_insecure_http=allow_insecure_http
            )
            if cas_res and cas_res.get("upload_id"):
                uid = str(cas_res["upload_id"])
        if not uid and cas_res is None:
            uid = upload_scene_binary(
                origin, token, scene_file, timeout=max(60.0, timeout), allow_insecure_http=allow_insecure_http
            )
        if uid:
            job_payload["upload_id"] = uid
        else:
            job_payload["blend_b64"] = base64.b64encode(shared_replace.read_bytes(scene_file)).decode("ascii")
    _status, snap = _request_json(
        f"{origin}/v1/jobs",
        method="POST",
        body={"op": str(op), "payload": job_payload, "timeout_seconds": float(timeout)},
        token=token,
        timeout=30.0,
    )
    jid = str(snap.get("job_id") or snap.get("id") or "")
    if not jid:
        raise OffloadError("Server did not return a job_id")
    return snap


def get_job_status(server_url, token, job_id, *, timeout=15.0, allow_insecure_http=False):
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    _status, snap = _request_json(f"{origin}/v1/jobs/{urllib.parse.quote(str(job_id), safe='')}", token=token, timeout=timeout)
    return snap


def cancel_job(server_url, token, job_id, *, timeout=15.0, allow_insecure_http=False):
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    _status, snap = _request_json(
        f"{origin}/v1/jobs/{urllib.parse.quote(str(job_id), safe='')}/cancel",
        method="POST", body={}, token=token, timeout=timeout,
    )
    return snap


def list_sessions(server_url, token, *, timeout=10.0, allow_insecure_http=False):
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    _status, snap = _request_json(f"{origin}/v1/sessions", token=token, timeout=timeout)
    return snap


@grant_guard.entry
def park_session(server_url, token, session_id, *, timeout=30.0, allow_insecure_http=False):
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    _status, snap = _request_json(
        f"{origin}/v1/sessions/{urllib.parse.quote(str(session_id), safe='')}/park",
        method="POST", body={}, token=token, timeout=timeout,
    )
    return snap


@grant_guard.entry
def wake_session(server_url, token, session_id, *, timeout=60.0, allow_insecure_http=False):
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    _status, snap = _request_json(
        f"{origin}/v1/sessions/{urllib.parse.quote(str(session_id), safe='')}/wake",
        method="POST", body={}, token=token, timeout=timeout,
    )
    return snap


def download_artifact(server_url, token, job_id, rel_path, dest_dir, *, timeout=120.0, allow_insecure_http=False):
    """Atomically download one confined job output artifact with length verification."""
    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    clean_rel = "/".join(seg for seg in str(rel_path).replace("\\", "/").split("/") if seg and seg not in {".", ".."})
    if not clean_rel:
        raise OffloadError("Empty artifact relative path")
    encoded = "/".join(urllib.parse.quote(seg, safe="") for seg in clean_rel.split("/"))
    url = f"{origin}/v1/jobs/{urllib.parse.quote(str(job_id), safe='')}/files/{encoded}"
    dest = (Path(dest_dir).resolve() / clean_rel).resolve()
    if not dest.is_relative_to(Path(dest_dir).resolve()):
        raise OffloadError(f"Refused unsafe artifact destination: {rel_path!r}")
    owned_paths.require_writable(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers=_headers(token, content_type=None), method="GET")
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_dl_", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        written = 0
        expected = None
        with os.fdopen(fd, "wb") as fh:
            with http_open(req, timeout=timeout) as resp:
                raw_cl = resp.headers.get("Content-Length")
                if raw_cl is not None:
                    try:
                        expected = int(raw_cl)
                    except ValueError:
                        expected = None
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
                    written += len(chunk)
        if expected is not None and written != expected:
            raise OffloadError(f"Truncated artifact download for {clean_rel}: expected {expected} B, got {written} B")
        shared_replace.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest


def run_offload_to_completion(server_url, token, op, payload, *, scene_file=None, dest_dir=None,
                              poll_interval=0.5, timeout=300.0, cancel_event=None, on_progress=None,
                              allow_insecure_http=False):
    """Full lifecycle off the main thread: upload -> submit -> poll -> download artifacts."""
    snap = submit_job(
        server_url, token, op, payload, scene_file=scene_file, timeout=timeout, allow_insecure_http=allow_insecure_http
    )
    jid = str(snap.get("job_id") or snap.get("id") or "")
    deadline = time.monotonic() + float(timeout)
    while True:
        if cancel_event is not None and cancel_event.is_set():
            try:
                cancel_job(server_url, token, jid, allow_insecure_http=allow_insecure_http)
            except Exception:
                pass
            return {"ok": False, "cancelled": True, "job_id": jid, "status": "cancelled"}
        cur = get_job_status(server_url, token, jid, allow_insecure_http=allow_insecure_http)
        st = str(cur.get("status") or cur.get("state") or "").lower()
        if callable(on_progress):
            on_progress(cur)
        if st in {"completed", "succeeded", "done", "failed", "error", "cancelled"}:
            break
        if time.monotonic() > deadline:
            try:
                cancel_job(server_url, token, jid, allow_insecure_http=allow_insecure_http)
            except Exception:
                pass
            raise OffloadError(f"Server job {jid} timed out after {timeout:.0f}s")
        time.sleep(max(0.1, float(poll_interval)))

    ok = st in {"completed", "succeeded", "done"} and bool(cur.get("ok", True))
    res = cur.get("result") if isinstance(cur.get("result"), dict) else {}
    inner = res.get("result") if isinstance(res.get("result"), dict) else res
    downloaded = []
    if ok and dest_dir is not None:
        arts = list(inner.get("artifacts") or ())
        if not arts and inner.get("exported_path"):
            arts = [Path(str(inner["exported_path"])).name]
        for rel in arts:
            downloaded.append(str(download_artifact(
                server_url, token, jid, rel, dest_dir, allow_insecure_http=allow_insecure_http
            )))
    return {
        "ok": ok,
        "job_id": jid,
        "status": st,
        "result": inner,
        "downloaded": downloaded,
        "error": cur.get("error") or inner.get("error") or "",
    }


from .server_farm_client import make_remote_worker_node  # noqa: E402,F401
