# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Durable parked-session checkpoint & preview snapshot store for headless Angelo (NO_NUMPY_OK).

Split out of ``server_session_transfer`` (500-line rule). Guarantees:
- Strict symlink/junction confinement under ``park_root``.
- Single-pass copy + SHA-256 verification (closes TOCTOU verify-vs-copy gap and halves FUSE I/O).
- Fault-tolerant per-manifest parsing (one corrupted manifest can never crash server boot).
- Persisted ``preview.glb`` + ``preview_report.json`` so cold-rehydrated parked sessions render
  the artist's last saved 3D scene immediately at 0 MB Blender RAM instead of a blank 404 canvas.
- Rollback safety: checkpoints are retained on disk across wakes and only purged on explicit
  ``DELETE /v1/sessions/{id}``, TTL expiry, or LRU quota eviction.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import math
from pathlib import Path
import re
import time

from . import owned_paths, shared_replace
from .server_codex_spec import MAX_HISTORY_TURNS

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PREVIEW_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,96}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PARKED_FORMAT = "angelo.parked-session/1"
MAX_MANIFEST_BYTES = 256 * 1024
MAX_PREVIEW_GLB_BYTES = 64 * 1024 * 1024


class CheckpointInvalidError(RuntimeError):
    """Raised when a parked checkpoint is missing, malformed, unconfined, or fails SHA-256 verification."""


class SessionCapacityError(RuntimeError):
    """Raised when creating or waking a session would exceed ``max_sessions``."""


def is_link(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def is_confined_path(root, target, *, want_file=True):
    """Return resolved ``Path`` iff ``target`` stays inside ``root`` with zero symlinks/junctions."""
    try:
        root_r = Path(root).resolve()
        cand = Path(target)
        if is_link(root_r):
            return None
        try:
            rel = cand.relative_to(Path(root))
        except ValueError:
            try:
                rel = cand.relative_to(root_r)
            except ValueError:
                return None
        cur = root_r
        for seg in rel.parts:
            cur = cur / seg
            if is_link(cur):
                return None
        resolved = cur.resolve()
        if not resolved.is_relative_to(root_r):
            return None
        if want_file and not resolved.is_file():
            return None
        if not want_file and not resolved.is_dir():
            return None
        return resolved
    except (OSError, ValueError):
        return None


def copy_and_sha256(src, dst, *, chunk_size=1024 * 1024):
    """Copy ``src`` to ``dst`` (nofollow) in one pass and return ``(sha256_hex, bytes_written)``."""
    h = hashlib.sha256()
    total = 0
    with shared_replace.open_file(src, nofollow=True) as sfh, open(dst, "wb") as dfh:
        while True:
            buf = sfh.read(chunk_size)
            if not buf:
                break
            h.update(buf)
            dfh.write(buf)
            total += len(buf)
    return h.hexdigest(), total


def sanitize_history(raw_history):
    """Return a bounded, plain-JSON copy of session turn history (no secrets or arbitrary objects)."""
    if not isinstance(raw_history, list):
        return []
    out = []
    for item in raw_history[-MAX_HISTORY_TURNS:]:
        if not isinstance(item, dict):
            continue
        raw_tc = item.get("tool_calls")
        tool_calls = []
        if isinstance(raw_tc, list):
            for tc in raw_tc[:64]:
                if isinstance(tc, dict):
                    tool_calls.append({"tool": str(tc.get("tool") or "")[:128], "ok": bool(tc.get("ok"))})
        ts_val = item.get("ts")
        ts_f = float(ts_val) if isinstance(ts_val, (int, float)) and math.isfinite(float(ts_val)) else 0.0
        out.append({
            "prompt": str(item.get("prompt") or "")[:1024],
            "reply": str(item.get("reply") or "")[:4096],
            "tool_calls": tool_calls,
            "ts": ts_f,
        })
    return out


def format_history_digest(history, *, max_turns=6, max_chars=2400):
    """Build a compact context digest from persisted turns so a cold-woken Codex thread retains intent."""
    clean = sanitize_history(history)
    if not clean:
        return ""
    lines = ["Prior session conversation summary (restored after idle sleep/restart):"]
    for idx, item in enumerate(clean[-max_turns:], 1):
        prompt = item["prompt"].replace("\n", " ").strip()[:220]
        reply = item["reply"].replace("\n", " ").strip()[:260]
        tools = ", ".join(tc["tool"] for tc in item["tool_calls"][:6] if tc.get("tool"))
        t_note = f" [tools: {tools}]" if tools else ""
        lines.append(f"{idx}. User: {prompt}{t_note} -> Assistant: {reply}")
    text = "\n".join(lines)
    return text[:max_chars]


def _safe_int(val, default=0, *, minimum=0):
    if isinstance(val, bool) or val is None:
        return default
    try:
        out = int(val)
    except (TypeError, ValueError):
        return default
    return max(minimum, out)


def _safe_float(val, default):
    if isinstance(val, bool) or val is None:
        return float(default)
    try:
        out = float(val)
    except (TypeError, ValueError):
        return float(default)
    return out if math.isfinite(out) else float(default)


def read_parked_manifest(park_root, session_id):
    """Validate and return a parked-session manifest from ``park_root/<session_id>`` or ``None``."""
    sid = str(session_id or "").strip()
    if not SESSION_ID_RE.match(sid):
        return None
    root = Path(park_root)
    if not root.is_dir() or is_link(root):
        return None
    pdir = is_confined_path(root, root / sid, want_file=False)
    if pdir is None:
        return None
    man_path = is_confined_path(root, pdir / "manifest.json", want_file=True)
    ckpt_path = is_confined_path(root, pdir / "checkpoint.blend", want_file=True)
    if man_path is None or ckpt_path is None:
        return None
    try:
        if man_path.stat().st_size > MAX_MANIFEST_BYTES:
            return None
        raw = json.loads(shared_replace.read_text(man_path, encoding="utf-8"))
        ckpt_st = ckpt_path.stat()
        ckpt_size = ckpt_st.st_size
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("format") != PARKED_FORMAT:
        return None
    if str(raw.get("session_id") or "") != sid:
        return None
    sha = str(raw.get("sha256") or "").strip().lower()
    if not SHA256_RE.match(sha) or ckpt_size <= 0:
        return None
    raw_bytes = raw.get("bytes")
    if isinstance(raw_bytes, int) and not isinstance(raw_bytes, bool) and raw_bytes > 0 and raw_bytes != ckpt_size:
        return None
    raw_tok = raw.get("preview_token")
    preview_token = str(raw_tok) if (isinstance(raw_tok, str) and PREVIEW_TOKEN_RE.match(raw_tok)) else None
    parked_at = _safe_float(raw.get("parked_at"), ckpt_st.st_mtime)
    created_at = _safe_float(raw.get("created_at"), parked_at)
    return {
        "format": PARKED_FORMAT,
        "session_id": sid,
        "sha256": sha,
        "bytes": ckpt_size,
        "parked_at": parked_at,
        "created_at": created_at,
        "turn_count": _safe_int(raw.get("turn_count"), 0, minimum=0),
        "park_count": _safe_int(raw.get("park_count"), 1, minimum=1),
        "wake_count": _safe_int(raw.get("wake_count"), 0, minimum=0),
        "cpu_only": bool(raw.get("cpu_only", False)),
        "enable_agent": bool(raw.get("enable_agent", False)),
        "enable_preview": bool(raw.get("enable_preview", preview_token is not None)),
        "preview_token": preview_token,
        "has_preview_glb": bool(raw.get("has_preview_glb", False)),
        "history": sanitize_history(raw.get("history")),
    }


def discover_parked_manifests(park_root):
    """Scan ``park_root`` for valid, confined parked-session manifests (fault-isolated, recency-ordered)."""
    root = Path(park_root)
    if not root.is_dir() or is_link(root):
        return []
    found = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    for entry in entries:
        if is_link(entry) or not entry.is_dir():
            continue
        try:
            manifest = read_parked_manifest(root, entry.name)
        except Exception:  # noqa: BLE001
            manifest = None
        if manifest is not None:
            found.append(manifest)
    # Most recently parked first so retention bounds keep newest work.
    found.sort(key=lambda m: float(m.get("parked_at") or 0.0), reverse=True)
    return found


def find_manifest_by_preview_token(park_root, token):
    """Locate a valid parked manifest matching ``token`` for lazy preview URL resolution."""
    tok = str(token or "").strip()
    if not PREVIEW_TOKEN_RE.match(tok):
        return None
    for manifest in discover_parked_manifests(park_root):
        if manifest.get("preview_token") == tok:
            return manifest
    return None


def save_preview_snapshot(pdir, preview):
    """Atomically persist the latest ``preview.glb`` + ``preview_report.json`` alongside the checkpoint."""
    if preview is None or getattr(preview, "closed", True):
        return False
    snap_fn = getattr(preview, "snapshot_bytes", None)
    if not callable(snap_fn):
        return False
    glb_bytes, report_bytes = snap_fn()
    if not glb_bytes or len(glb_bytes) > MAX_PREVIEW_GLB_BYTES:
        return False
    glb_tmp = pdir / "preview.glb.tmp"
    glb_tmp.write_bytes(glb_bytes)
    shared_replace.replace(glb_tmp, pdir / "preview.glb")
    if report_bytes and len(report_bytes) <= MAX_MANIFEST_BYTES:
        rep_tmp = pdir / "preview_report.json.tmp"
        rep_tmp.write_bytes(report_bytes)
        shared_replace.replace(rep_tmp, pdir / "preview_report.json")
    return True


def load_preview_snapshot(park_root, session_id):
    """Read confined persisted ``(glb_bytes, report_dict)`` for a parked session if available."""
    pdir = is_confined_path(park_root, Path(park_root) / str(session_id), want_file=False)
    if pdir is None:
        return b"", None
    glb_p = is_confined_path(park_root, pdir / "preview.glb", want_file=True)
    if glb_p is None:
        return b"", None
    try:
        if glb_p.stat().st_size > MAX_PREVIEW_GLB_BYTES:
            return b"", None
        glb = shared_replace.read_bytes(glb_p)
    except OSError:
        return b"", None
    report = None
    rep_p = is_confined_path(park_root, pdir / "preview_report.json", want_file=True)
    if rep_p is not None:
        try:
            if rep_p.stat().st_size <= MAX_MANIFEST_BYTES:
                parsed = json.loads(shared_replace.read_text(rep_p, encoding="utf-8"))
                if isinstance(parsed, dict):
                    report = parsed
        except (OSError, ValueError):
            report = None
    return glb, report


def attach_rehydrated_state(session, manifest, *, preview_cls, token_in_use=False, frame_ancestors=None):
    """Populate a freshly constructed ``HeadlessSession`` in zero-RAM parked state from ``manifest``."""
    session.worker = None
    session.parked = True
    session.parked_at = float(manifest["parked_at"])
    session.parked_bytes = int(manifest["bytes"])
    session.created_at = float(manifest["created_at"])
    session.turn_count = int(manifest["turn_count"])
    session.park_count = int(manifest["park_count"])
    session.wake_count = int(manifest["wake_count"])
    session.history = sanitize_history(manifest.get("history"))
    if session.enable_preview and session.preview_mode != "local":
        tok = None if token_in_use else manifest.get("preview_token")
        kwargs = {"token": tok, "session_id": session.session_id}
        if frame_ancestors:
            kwargs["frame_ancestors"] = frame_ancestors
        session.preview = preview_cls(**kwargs)
        glb, rep = load_preview_snapshot(session._park_root, session.session_id)
        if glb:
            session.preview.publish(glb, rep or {"status": "parked"})
        if hasattr(session.preview, "mark_parked"):
            session.preview.mark_parked(parked_at=session.parked_at)
    return session


def purge_parked_dir(park_root, session_id):
    """Remove a confined ``park_root/<session_id>`` directory if present."""
    pdir = is_confined_path(park_root, Path(park_root) / str(session_id), want_file=False)
    if pdir is not None:
        owned_paths.remove_tree(pdir)
        return True
    return False


def park_sessions_parallel(sessions, busy_error_cls, *, deadline_s=6.0):
    """Concurrently checkpoint active sessions within ``deadline_s`` (for SIGTERM / FC PreStop)."""
    live = [s for s in sessions if not s.parked and s.worker is not None and s.worker.alive]
    if not live:
        return {"parked": 0, "skipped_busy": 0, "failed": 0}
    end_at = time.monotonic() + max(1.0, float(deadline_s))
    drain_end = min(end_at - 1.0, time.monotonic() + 1.5)
    while time.monotonic() < drain_end and any(s.active_ops > 0 for s in live):
        time.sleep(0.05)
    workers_to_close = []
    parked, skipped_busy, failed = 0, 0, 0

    def _park_one(sess):
        return sess.park(close_worker=False, timeout=max(0.5, end_at - time.monotonic()))

    ex = ThreadPoolExecutor(max_workers=min(8, len(live)), thread_name_prefix="angelo-park")
    try:
        futs = {ex.submit(_park_one, s): s for s in live}
        try:
            for fut in as_completed(futs, timeout=max(0.5, end_at - time.monotonic())):
                try:
                    res = fut.result()
                    if isinstance(res, dict) and res.get("ok"):
                        parked += 1
                        w = res.get("_worker_to_close")
                        if w is not None:
                            workers_to_close.append(w)
                    else:
                        failed += 1
                except busy_error_cls:
                    skipped_busy += 1
                except Exception:  # noqa: BLE001
                    failed += 1
        except TimeoutError:
            failed += sum(1 for f in futs if not f.done())
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    for w in workers_to_close:
        try:
            w.close()
        except Exception:  # noqa: BLE001
            pass
    return {"parked": parked, "skipped_busy": skipped_busy, "failed": failed}
