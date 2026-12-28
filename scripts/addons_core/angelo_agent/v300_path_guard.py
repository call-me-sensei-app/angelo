# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared path confinement and safe filename sanitization for v2.6-v3.0 I/O ops (NO_NUMPY_OK)."""

import contextlib
import hashlib
import os
from pathlib import Path
import sys
import threading

from . import owned_paths
from .refusal_codes import RefusalError

_STATE = threading.local()
_WIN_RESERVED_STEMS = frozenset({
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *(f"COM{n}" for n in range(10)),
    *(f"LPT{n}" for n in range(10)),
})


def _is_within(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def safe_filename(name, fallback="asset", max_len=48):
    """Return a cross-platform ASCII single-segment filename stem safe against path traversal,
    Windows reserved device names (CON/PRN/AUX/NUL/COM0-9/LPT0-9), and CJK/Unicode collisions."""
    raw = str(name or "")
    cleaned = "".join(ch if (ch.isascii() and (ch.isalnum() or ch in "_-")) else "_" for ch in raw).strip("._-")
    changed = cleaned != raw
    if not cleaned:
        cleaned = str(fallback or "asset")
        changed = True
    max_len = max(12, int(max_len))
    if len(cleaned) > max_len:
        changed = True
    if changed and raw:
        digest = hashlib.sha256(raw.encode("utf-8", errors="surrogatepass")).hexdigest()[:8]
        prefix = cleaned[: max(1, max_len - 9)].rstrip("._-") or str(fallback or "asset")
        cleaned = f"{prefix}_{digest}"
    else:
        cleaned = cleaned[:max_len]
    if cleaned.split(".", 1)[0].rstrip(" ").upper() in _WIN_RESERVED_STEMS:
        digest = hashlib.sha256(raw.encode("utf-8", errors="surrogatepass")).hexdigest()[:8]
        cleaned = f"f_{cleaned}_{digest}"[:max_len]
    return cleaned


@contextlib.contextmanager
def server_confinement(job_dir, allowed_input_roots=()):
    """Bind an isolated job_dir and read-only allowed_input_roots for the current worker thread."""
    prev = getattr(_STATE, "scope", None)
    _STATE.scope = (
        Path(job_dir).resolve(),
        tuple(Path(r).resolve() for r in (allowed_input_roots or ())),
    )
    try:
        yield
    finally:
        _STATE.scope = prev


def current_server_scope():
    return getattr(_STATE, "scope", None)


def _expand_blend_relative(text):
    if text.startswith("//"):
        try:
            import bpy
            expanded = bpy.path.abspath(text)
            if expanded:
                return str(expanded)
        except Exception:  # noqa: BLE001
            pass
    return text


def _enforce_deny_read(raw_norm, resolved, workspaces=()):
    """Enforce Angelo's deny-read policy on both raw normalized and symlink-resolved paths."""
    from . import policy_deny_read, policy_globs

    active = policy_deny_read._active_projects()
    ws = tuple(dict.fromkeys((*(str(w) for w in (workspaces or ()) if w), *active)))
    candidates = [raw_norm]
    if resolved != raw_norm:
        candidates.append(resolved)
    if os.path.islink(raw_norm):
        candidates.append(raw_norm.parent)
    for cand in candidates:
        denied = policy_deny_read.denies(cand, workspaces=ws) if ws else policy_deny_read.denies(cand)
        if denied:
            raise RefusalError(policy_deny_read.TOOL_DENIED, code="READ_ONLY")

    # Also match raw_norm directly (without symlink dereferencing) against enforced literal/glob rules
    # so a symlink whose own name/path matches a deny-read glob is refused even if its target is allowed.
    if raw_norm != resolved:
        rules = policy_deny_read.enforced(workspaces=ws) if ws else policy_deny_read.enforced()
        if rules.paths or rules.globs:
            raw_folded = policy_globs.fold(str(raw_norm), sys.platform)
            for literal in rules.paths:
                folded = policy_globs.fold(literal, sys.platform).rstrip("/")
                if raw_folded == folded or raw_folded.startswith(folded + "/"):
                    raise RefusalError(policy_deny_read.TOOL_DENIED, code="READ_ONLY")
            escapes = sys.platform != "win32"
            if any(policy_globs.matches(pattern, raw_folded, escapes) for pattern in rules.globs):
                raise RefusalError(policy_deny_read.TOOL_DENIED, code="READ_ONLY")


def require_write_path(raw_path, default_name=None, *, forbid_symlinks=False):
    """Validate and resolve an output file or directory path under active server or native guard confinement."""
    text = str(raw_path or "").strip()
    if "\0" in text:
        raise RefusalError("Output path contains NUL byte", code="READ_ONLY")
    scope = current_server_scope()
    if scope is not None:
        job_dir, roots = scope
        if not text:
            if not default_name:
                raise RefusalError("Output path is required", code="VALIDATION")
            target = job_dir / default_name
        else:
            p = Path(text)
            target = p if p.is_absolute() else (job_dir / p)
        raw_norm = Path(os.path.abspath(str(target)))
        if forbid_symlinks:
            _check_no_symlinks(raw_norm)
        resolved = Path(os.path.realpath(raw_norm))
        if not _is_within(resolved, job_dir):
            raise RefusalError(f"Output path escapes isolated job workspace: {raw_path!r}", code="READ_ONLY")
        _enforce_deny_read(raw_norm, resolved, workspaces=(job_dir, *roots))
        _enforce_private_roots(raw_norm, resolved)
        owned_paths.vouch(resolved, persist=False)
        return resolved

    if not text:
        raise RefusalError("Output path is required", code="VALIDATION")
    expanded = os.path.expanduser(_expand_blend_relative(text))
    raw_norm = Path(os.path.abspath(expanded))
    if forbid_symlinks:
        _check_no_symlinks(raw_norm)
    resolved = Path(os.path.realpath(raw_norm))
    _enforce_deny_read(raw_norm, resolved)
    _enforce_private_roots(raw_norm, resolved)
    try:
        owned_paths.require_writable(resolved)
    except PermissionError as err:
        raise RefusalError(str(err), code="READ_ONLY") from err
    return resolved


def _enforce_private_roots(raw_norm, resolved):
    """Refuse reading or writing Angelo's own private state/profile/credential roots via raw path args."""
    from . import private_conventions, private_roots

    conv = private_conventions.Convention()
    registered = [private_conventions.key(r) for r in private_roots.registered()]
    for cand in (raw_norm, resolved):
        ckey = private_conventions.key(cand)
        if any(private_conventions.inside(ckey, rkey) for rkey in registered):
            raise RefusalError("Angelo private state, profiles, and snapshots cannot be accessed by raw path", code="READ_ONLY")
        if conv.private_path(cand):
            raise RefusalError("Application state and credential directories cannot be accessed by raw path", code="READ_ONLY")


def _check_no_symlinks(raw_norm):
    """Refuse symlinks/junctions on target or user-controlled ancestors before resolving."""
    os_roots = frozenset({"/var", "/tmp", "/etc"}) if sys.platform == "darwin" else frozenset()
    if raw_norm.is_symlink() or getattr(raw_norm, "is_junction", lambda: False)():
        raise RefusalError("Input path must be a regular file, not a symlink or junction", code="READ_ONLY")
    cur = raw_norm.parent
    checked = 0
    while cur != cur.parent and checked < 64:
        checked += 1
        if str(cur) not in os_roots:
            if cur.is_symlink() or getattr(cur, "is_junction", lambda: False)():
                raise RefusalError("Input path cannot traverse a symlink or junction directory", code="READ_ONLY")
        cur = cur.parent


def require_read_path(raw_path, *, forbid_symlinks=False):
    """Validate and resolve a read-only input path under server confinement, deny-read policy, and private-root guards."""
    text = str(raw_path or "").strip()
    if not text or "\0" in text:
        raise RefusalError("Invalid input path", code="VALIDATION")
    scope = current_server_scope()
    if scope is not None:
        job_dir, roots = scope
        p = Path(text)
        target = p if p.is_absolute() else (job_dir / p)
        raw_norm = Path(os.path.abspath(str(target)))
        if forbid_symlinks:
            _check_no_symlinks(raw_norm)
        resolved = Path(os.path.realpath(raw_norm))
        if not (_is_within(resolved, job_dir) or any(_is_within(resolved, r) for r in roots)):
            raise RefusalError(f"Input path is outside job workspace and allowed input roots: {raw_path!r}", code="READ_ONLY")
        _enforce_deny_read(raw_norm, resolved, workspaces=(job_dir, *roots))
        _enforce_private_roots(raw_norm, resolved)
        return resolved
    expanded = os.path.expanduser(_expand_blend_relative(text))
    raw_norm = Path(os.path.abspath(expanded))
    if forbid_symlinks:
        _check_no_symlinks(raw_norm)
    resolved = Path(os.path.realpath(raw_norm))
    _enforce_deny_read(raw_norm, resolved)
    _enforce_private_roots(raw_norm, resolved)
    return resolved
