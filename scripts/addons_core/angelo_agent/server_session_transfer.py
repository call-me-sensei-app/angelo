# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Park/wake checkpointing, RSS recycling, GPU transfer handoff, gateway turn scope, and SSE streaming.

Split from ``server_session`` (500-line rule); durable storage helpers live in ``server_park_store``.
"""

import contextlib
import json
from pathlib import Path
import time

from . import owned_paths, server_gateway_auth, server_park_store as _store, shared_replace

CheckpointInvalidError = _store.CheckpointInvalidError
SessionCapacityError = _store.SessionCapacityError
attach_rehydrated_state = _store.attach_rehydrated_state
discover_parked_manifests = _store.discover_parked_manifests
find_manifest_by_preview_token = _store.find_manifest_by_preview_token
format_history_digest = _store.format_history_digest
purge_parked_dir = _store.purge_parked_dir
read_parked_manifest = _store.read_parked_manifest


def park_session(session, busy_error_cls, *, close_worker=True, timeout=None):
    """Checkpoint the live scene + preview snapshot to disk and exit the Blender worker (zero RAM)."""
    with session._lock:
        with session._state_lock:
            if session._closed:
                return {"ok": False, "error": "Session is closed"}
            if session.parked:
                return {
                    "ok": True, "session_id": session.session_id, "state": "parked",
                    "parked_bytes": session.parked_bytes, "parked_at": session.parked_at,
                }
            if session._active_ops > 0:
                raise busy_error_cls("Cannot park a session while an operation is active")
            session._lifecycle = "parking"
        if session.worker is None or not session.worker.alive:
            with session._state_lock:
                session._lifecycle = "stopped"
            raise RuntimeError("Cannot park a session without a live worker")
        try:
            pdir = session._park_dir()
            pdir.mkdir(parents=True, exist_ok=True)
            owned_paths.own(pdir)
            ckpt_rel = "_parked_checkpoint.blend"
            eff_timeout = float(session.job_timeout if timeout is None else timeout)
            saved = session.worker.call(
                "session_save", payload={"output_path": ckpt_rel},
                job_id=f"{session.session_id}-park", job_dir=str(session.session_dir), timeout=eff_timeout,
            )
            if not isinstance(saved, dict) or not saved.get("ok"):
                err = (saved or {}).get("error") if isinstance(saved, dict) else "Failed to checkpoint session"
                raise RuntimeError(err or "Failed to checkpoint session for parking")
            src_ckpt = session.session_dir / ckpt_rel
            if not src_ckpt.is_file() or src_ckpt.stat().st_size <= 0:
                raise RuntimeError(f"Session checkpoint file was not written during park: {ckpt_rel}")
            dst_ckpt = pdir / "checkpoint.blend"
            dst_tmp = pdir / "checkpoint.blend.tmp"
            # Single-pass copy + SHA-256 eliminates full-file read-back over FUSE/NAS.
            digest, nbytes = _store.copy_and_sha256(src_ckpt, dst_tmp)
            try:
                src_ckpt.unlink(missing_ok=True)
            except OSError:
                pass
            shared_replace.replace(dst_tmp, dst_ckpt)
            has_preview_glb = _store.save_preview_snapshot(pdir, session.preview)
            now_ts = time.time()
            next_park_count = int(session.park_count) + 1
            prev_tok = (
                session.preview.token
                if (session.preview is not None and not session.preview.closed)
                else None
            )
            manifest = {
                "format": _store.PARKED_FORMAT,
                "session_id": session.session_id,
                "sha256": digest, "bytes": nbytes, "parked_at": now_ts,
                "created_at": float(session.created_at),
                "turn_count": int(session.turn_count),
                "park_count": next_park_count,
                "wake_count": int(session.wake_count),
                "cpu_only": bool(session.cpu_only),
                "enable_agent": bool(session.enable_agent),
                "enable_preview": bool(session.enable_preview),
                "preview_token": prev_tok,
                "has_preview_glb": bool(has_preview_glb),
                "history": _store.sanitize_history(session.history),
            }
            man_tmp = pdir / "manifest.json.tmp"
            man_tmp.write_text(json.dumps(manifest, separators=(",", ":")), encoding="utf-8")
            shared_replace.replace(man_tmp, pdir / "manifest.json")

            old_worker, session.worker = session.worker, None
            with session._state_lock:
                session.parked = True
                session.parked_at = now_ts
                session.parked_bytes = nbytes
                session.park_count = next_park_count
                session._lifecycle = "parked"
        except BaseException:
            with session._state_lock:
                if not session.parked and not session._closed:
                    session._lifecycle = "running"
            raise

    if session.preview is not None and hasattr(session.preview, "mark_parked"):
        try:
            session.preview.mark_parked(parked_at=now_ts)
        except Exception:  # noqa: BLE001
            pass
    if session.gpu_pool is not None:
        session.gpu_pool.release_session(session.session_id)
    release_gateway_slot(session)
    if close_worker:
        try:
            old_worker.close()
        except Exception:  # noqa: BLE001
            pass
    session._emit_event("session_parked", {
        "session_id": session.session_id, "parked_bytes": nbytes, "parked_at": now_ts,
    })
    res = {
        "ok": True, "session_id": session.session_id, "state": "parked",
        "parked_bytes": nbytes, "parked_at": now_ts, "sha256": digest,
    }
    if not close_worker:
        res["_worker_to_close"] = old_worker
    return res


def wake_session_locked(session):
    """Boot a fresh worker and restore the SHA-256-verified parked checkpoint (caller holds ``_lock``).

    Retains the committed checkpoint on disk after wake as a crash/OOM recovery point; explicit
    ``DELETE /v1/sessions/{id}``, TTL expiry, or LRU quota eviction handles final removal.
    """
    if not session.parked:
        return
    gate_fn = getattr(session, "_wake_gate", None)
    gate_ctx = gate_fn(session) if callable(gate_fn) else contextlib.nullcontext()
    with gate_ctx:
        if not session.parked:
            return
        with session._state_lock:
            session._lifecycle = "waking"
        session._emit_event("session_waking", {"session_id": session.session_id})
        if session.preview is not None and hasattr(session.preview, "mark_waking"):
            try:
                session.preview.mark_waking()
            except Exception:  # noqa: BLE001
                pass
        restore_dst = None
        fresh = None
        try:
            pdir = _store.is_confined_path(session._park_root, session._park_root / session.session_id, want_file=False)
            man_path = _store.is_confined_path(session._park_root, (pdir / "manifest.json") if pdir else Path(), want_file=True)
            ckpt_path = _store.is_confined_path(session._park_root, (pdir / "checkpoint.blend") if pdir else Path(), want_file=True)
            if pdir is None or man_path is None or ckpt_path is None:
                raise CheckpointInvalidError(f"Parked checkpoint missing or unconfined for session {session.session_id}")
            try:
                manifest = json.loads(shared_replace.read_text(man_path, encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise CheckpointInvalidError(f"Unreadable parked manifest for session {session.session_id}") from exc
            expected_sha = str((manifest or {}).get("sha256") or "").strip().lower()
            if (
                not isinstance(manifest, dict)
                or manifest.get("format") != _store.PARKED_FORMAT
                or str(manifest.get("session_id") or "") != session.session_id
                or not _store.SHA256_RE.match(expected_sha)
            ):
                raise CheckpointInvalidError(f"Invalid parked checkpoint manifest for session {session.session_id}")

            # Copy to private local scratch while hashing in one pass so verified == loaded bytes.
            restore_rel = "_wake_restore.blend"
            restore_dst = session.session_dir / restore_rel
            actual_sha, _nbytes = _store.copy_and_sha256(ckpt_path, restore_dst)
            if actual_sha != expected_sha:
                raise CheckpointInvalidError(f"Parked checkpoint digest mismatch for session {session.session_id}")

            fresh = session._make_worker()
            fresh.start()
            reloaded = fresh.call(
                "session_load", payload={"input_blend": restore_rel},
                job_id=f"{session.session_id}-wake", job_dir=str(session.session_dir), timeout=session.job_timeout,
            )
            if not isinstance(reloaded, dict) or not reloaded.get("ok"):
                err = (reloaded or {}).get("error") if isinstance(reloaded, dict) else "Failed to reload checkpoint"
                raise RuntimeError(err or "Failed to reload parked checkpoint")
            session.worker = fresh
            fresh = None
            with session._state_lock:
                session.parked = False
                session.parked_at = None
                session.parked_bytes = 0
                session.wake_count += 1
                session.last_used = time.monotonic()
                session._scene_gen += 1
                session._last_transfer_gen = 0
                session._last_transfer_digest = ""
                session._lifecycle = "running"
        except BaseException:
            if fresh is not None:
                try:
                    fresh.close()
                except Exception:  # noqa: BLE001
                    pass
            with session._state_lock:
                if session.parked:
                    session._lifecycle = "parked"
            raise
        finally:
            if restore_dst is not None:
                try:
                    restore_dst.unlink(missing_ok=True)
                except OSError:
                    pass
    if session.preview is not None and not session.preview.closed:
        try:
            session.refresh_preview(force=True)
        except Exception:  # noqa: BLE001
            pass
    session._emit_event("session_woke", {"session_id": session.session_id, "wake_count": session.wake_count})


def check_rss_budget_locked(session):
    """Enforce ``max_rss_mb`` on stateful workers by checkpointing and transparently recycling."""
    if session._closed or session.worker is None:
        return
    if not session.worker.alive:
        with session._state_lock:
            session._closed = True
            session._lifecycle = "closed"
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
        with session._state_lock:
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
    """Stream session chat/tool/preview events over SSE with restart-safe cursor resync."""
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
        with session._event_cond:
            if cursor > session._event_seq:
                cursor = 0
                wfile.write(
                    f"event: resync\ndata: {json.dumps({'seq': session._event_seq})}\n\n".encode("utf-8")
                )
                wfile.flush()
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
                if any(ev.get("type") == "session_parked" for ev in batch):
                    break
            else:
                wfile.write(b": keep-alive\n\n")
                wfile.flush()
        if session._closed:
            wfile.write(b"event: closed\ndata: {}\n\n")
            wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass


def release_gateway_slot(session):
    """Release any sticky loopback gateway auth slot owned by ``session``."""
    proxy = getattr(getattr(session, "codex_runtime", None), "gateway_proxy", None)
    if proxy is not None:
        try:
            proxy.release_session(session.session_id)
        except Exception:  # noqa: BLE001
            pass


@contextlib.contextmanager
def agent_turn_scope(session, agent_token=""):
    """Bind an ephemeral per-request gateway token to a session slot for one turn and redact on error."""
    tok = str(agent_token or "").strip()
    proxy = getattr(getattr(session, "codex_runtime", None), "gateway_proxy", None)
    if proxy is None:
        if tok:
            raise PermissionError("Per-request agent tokens are disabled on this server")
        yield None
        return
    if not tok:
        raise PermissionError("Missing per-request agent token (X-Angelo-Agent-Token)")
    slot_idx, slot_mp = proxy.acquire_turn_slot(session.session_id, tok)
    with session._state_lock:
        if getattr(session, "_slot_provider", None) != slot_mp:
            session.thread_id = None
            session._slot_provider = slot_mp
    timed_out = False
    try:
        yield slot_mp
    except TimeoutError as exc:
        timed_out = True
        proxy.quarantine_slot(slot_idx)
        if tok and getattr(exc, "args", None):
            exc.args = tuple(
                server_gateway_auth.redact_secret(a, tok) if isinstance(a, str) else a
                for a in exc.args
            )
        raise
    except BaseException as exc:
        if tok and getattr(exc, "args", None):
            exc.args = tuple(
                proxy.redact_all_active_tokens(server_gateway_auth.redact_secret(a, tok))
                if isinstance(a, str) else a
                for a in exc.args
            )
        raise
    finally:
        if not timed_out:
            proxy.release_turn_slot(slot_idx)


def extract_result_images(obj, limit=6):
    """Strip nested ``png_b64`` / ``images_b64`` fields and return ``(cleaned, unique_b64s[:limit])``."""
    images = []
    seen = set()

    def _add(b64):
        if isinstance(b64, str) and b64 and b64 not in seen:
            seen.add(b64)
            images.append(b64)

    def _walk(node):
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if k == "png_b64" and isinstance(v, str) and v:
                    _add(v)
                elif k == "images_b64" and isinstance(v, list):
                    for item in v:
                        _add(item)
                else:
                    out[k] = _walk(v)
            return out
        if isinstance(node, list):
            return [_walk(item) for item in node]
        return node

    return _walk(obj), images[:limit]
