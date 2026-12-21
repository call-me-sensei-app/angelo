# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Park/wake checkpointing, RSS recycling, GPU transfer handoff, and SSE streaming for ``HeadlessSession``.

Split from ``server_session`` (500-line rule).
"""

import json
import os
from pathlib import Path
import shutil
import time

from . import owned_paths, shared_replace


def _copy_shared(src, dst):
    with shared_replace.open_file(src, nofollow=True) as sfh, open(dst, "wb") as dfh:
        shutil.copyfileobj(sfh, dfh, 1024 * 1024)


def park_session(session, busy_error_cls):
    """Checkpoint the live scene to disk and exit the Blender worker (zero RAM while parked)."""
    with session._lock:
        if session._closed:
            return {"ok": False, "error": "Session is closed"}
        if session.parked:
            return {
                "ok": True, "session_id": session.session_id, "state": "parked",
                "parked_bytes": session.parked_bytes, "parked_at": session.parked_at,
            }
        if session._active_ops > 0:
            raise busy_error_cls("Cannot park a session while an operation is active")
        if session.worker is None or not session.worker.alive:
            raise RuntimeError("Cannot park a session without a live worker")
        pdir = session._park_dir()
        pdir.mkdir(parents=True, exist_ok=True)
        owned_paths.own(pdir)
        ckpt_rel = "_parked_checkpoint.blend"
        saved = session.worker.call(
            "session_save", payload={"output_path": ckpt_rel},
            job_id=f"{session.session_id}-park", job_dir=str(session.session_dir), timeout=session.job_timeout,
        )
        if not isinstance(saved, dict) or not saved.get("ok"):
            err = (saved or {}).get("error") if isinstance(saved, dict) else "Failed to checkpoint session"
            raise RuntimeError(err or "Failed to checkpoint session for parking")
        src_ckpt = session.session_dir / ckpt_rel
        if not src_ckpt.is_file() or src_ckpt.stat().st_size <= 0:
            raise RuntimeError(f"Session checkpoint file was not written during park: {ckpt_rel}")
        dst_ckpt = pdir / "checkpoint.blend"
        dst_tmp = pdir / "checkpoint.blend.tmp"
        try:
            shared_replace.replace(src_ckpt, dst_tmp)
        except OSError:
            _copy_shared(src_ckpt, dst_tmp)
            try:
                src_ckpt.unlink(missing_ok=True)
            except OSError:
                pass
        shared_replace.replace(dst_tmp, dst_ckpt)
        from .server_gpu_pool import file_sha256
        digest = file_sha256(dst_ckpt)
        nbytes = dst_ckpt.stat().st_size
        now_ts = time.time()
        manifest = {
            "format": "angelo.parked-session/1",
            "session_id": session.session_id,
            "sha256": digest, "bytes": nbytes, "parked_at": now_ts,
            "turn_count": session.turn_count, "cpu_only": session.cpu_only,
        }
        man_tmp = pdir / "manifest.json.tmp"
        man_tmp.write_text(json.dumps(manifest, separators=(",", ":")), encoding="utf-8")
        shared_replace.replace(man_tmp, pdir / "manifest.json")

        old_worker, session.worker = session.worker, None
        session.parked = True
        session.parked_at = now_ts
        session.parked_bytes = nbytes
        session.park_count += 1
    if session.gpu_pool is not None:
        session.gpu_pool.release_session(session.session_id)
    try:
        old_worker.close()
    except Exception:  # noqa: BLE001
        pass
    session._emit_event("session_parked", {"session_id": session.session_id, "parked_bytes": nbytes})
    return {
        "ok": True, "session_id": session.session_id, "state": "parked",
        "parked_bytes": nbytes, "parked_at": now_ts, "sha256": digest,
    }


def wake_session_locked(session):
    """Boot a fresh worker and restore the SHA-256-verified parked checkpoint (caller holds ``_lock``)."""
    if not session.parked:
        return
    pdir = session._park_dir()
    man_path = pdir / "manifest.json"
    ckpt_path = pdir / "checkpoint.blend"
    if not man_path.is_file() or not ckpt_path.is_file():
        raise RuntimeError(f"Parked checkpoint missing for session {session.session_id}")
    manifest = json.loads(shared_replace.read_text(man_path, encoding="utf-8"))
    from .server_gpu_pool import file_sha256
    if file_sha256(ckpt_path) != manifest.get("sha256"):
        raise RuntimeError(f"Parked checkpoint digest mismatch for session {session.session_id}")

    restore_rel = "_wake_restore.blend"
    restore_dst = session.session_dir / restore_rel
    _copy_shared(ckpt_path, restore_dst)
    fresh = session._make_worker()
    try:
        fresh.start()
        reloaded = fresh.call(
            "session_load", payload={"input_blend": restore_rel},
            job_id=f"{session.session_id}-wake", job_dir=str(session.session_dir), timeout=session.job_timeout,
        )
        if not isinstance(reloaded, dict) or not reloaded.get("ok"):
            err = (reloaded or {}).get("error") if isinstance(reloaded, dict) else "Failed to reload checkpoint"
            raise RuntimeError(err or "Failed to reload parked checkpoint")
        session.worker = fresh
        session.parked = False
        session.parked_at = None
        session.parked_bytes = 0
        session.wake_count += 1
        session.last_used = time.monotonic()
        session._scene_gen += 1
    except BaseException:
        try:
            fresh.close()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        try:
            restore_dst.unlink(missing_ok=True)
        except OSError:
            pass
    owned_paths.remove_tree(pdir)
    session._emit_event("session_woke", {"session_id": session.session_id, "wake_count": session.wake_count})


def check_rss_budget_locked(session):
    """Enforce ``max_rss_mb`` on stateful workers by checkpointing and transparently recycling."""
    if session._closed or session.worker is None:
        return
    if not session.worker.alive:
        session._closed = True
        return
    if session.max_rss_mb <= 0.0:
        return
    rss_fn = getattr(session.worker, "rss_mb", None)
    rss = rss_fn() if callable(rss_fn) else None
    if rss is None or rss <= session.max_rss_mb:
        return
    ckpt_rel = "_rss_checkpoint.blend"
    saved = session.worker.call(
        "session_save", payload={"output_path": ckpt_rel},
        job_id=session.session_id, job_dir=str(session.session_dir), timeout=session.job_timeout,
    )
    if not isinstance(saved, dict) or not saved.get("ok"):
        return
    ckpt_path = session.session_dir / ckpt_rel
    old_worker = session.worker
    fresh = session._make_worker()
    try:
        fresh.start()
        reloaded = fresh.call(
            "session_load", payload={"input_blend": ckpt_rel},
            job_id=session.session_id, job_dir=str(session.session_dir), timeout=session.job_timeout,
        )
        if not isinstance(reloaded, dict) or not reloaded.get("ok"):
            raise RuntimeError("Failed to reload RSS checkpoint")
        session.worker = fresh
        session.rss_recycles += 1
        old_worker.close()
    except Exception:  # noqa: BLE001
        fresh.close()
    finally:
        try:
            ckpt_path.unlink(missing_ok=True)
        except OSError:
            pass


def prepare_gpu_transfer_locked(session):
    """Ensure an up-to-date generation-tagged content-hashed ``.blend`` snapshot exists for the GPU pool."""
    gen = session._scene_gen
    transfer_rel = f"_gpu_transfer_{gen}.blend"
    transfer_path = session.session_dir / transfer_rel
    if session._last_transfer_gen == gen and session._last_transfer_digest and transfer_path.is_file():
        return transfer_path, session._last_transfer_digest
    saved = session._call_worker("session_save", {"output_path": transfer_rel})
    if not isinstance(saved, dict) or not saved.get("ok"):
        err = (saved or {}).get("error") if isinstance(saved, dict) else "Failed to snapshot scene for GPU worker"
        raise RuntimeError(err or "Failed to snapshot scene for GPU worker")
    if not transfer_path.is_file() or transfer_path.stat().st_size <= 0:
        raise RuntimeError(f"GPU transfer snapshot was not written: {transfer_rel}")
    from .server_gpu_pool import file_sha256
    digest = file_sha256(transfer_path)
    prev_path = session._last_transfer_path
    session._last_transfer_gen = gen
    session._last_transfer_digest = digest
    session._last_transfer_path = transfer_path
    if prev_path is not None and prev_path != transfer_path:
        try:
            Path(prev_path).unlink(missing_ok=True)
        except OSError:
            pass
    return transfer_path, digest


def stream_sse(session, target, *, timeout=None, max_wait_s=60.0, last_event_id=0):
    """Stream session chat/tool/preview events over SSE using monotonic sequence cursors."""
    eff_wait = float(max_wait_s if timeout is None else timeout)
    if hasattr(target, "send_response") and hasattr(target, "wfile"):
        target.close_connection = True
        target.send_response(200)
        target.send_header("Content-Type", "text/event-stream; charset=utf-8")
        target.send_header("Cache-Control", "no-store")
        target.send_header("Connection", "close")
        target.end_headers()
        wfile = target.wfile
    else:
        wfile = target
    cursor = max(0, int(last_event_id or 0))
    deadline = time.monotonic() + eff_wait
    try:
        while not session._closed and time.monotonic() < deadline:
            with session._event_cond:
                start_idx = max(0, cursor - session._event_base)
                batch = session._events[start_idx:]
                if not batch and not session._closed:
                    remaining = max(0.05, min(15.0, deadline - time.monotonic()))
                    session._event_cond.wait(timeout=remaining)
                    start_idx = max(0, cursor - session._event_base)
                    batch = session._events[start_idx:]
            if batch:
                for ev in batch:
                    payload = json.dumps(ev, ensure_ascii=False).encode("utf-8")
                    wfile.write(
                        f"id: {ev['seq']}\nevent: {ev['type']}\ndata: ".encode("utf-8") + payload + b"\n\n"
                    )
                    cursor = ev["seq"]
                wfile.flush()
            else:
                wfile.write(b": keep-alive\n\n")
                wfile.flush()
        if session._closed:
            wfile.write(b"event: closed\ndata: {}\n\n")
            wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
