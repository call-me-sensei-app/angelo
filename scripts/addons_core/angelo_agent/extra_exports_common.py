# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared confinement, atomic write-verify-commit, formatting, and XML/ID helpers for exporters (NO_NUMPY_OK)."""

import math
import os
import re
import uuid


def fmt_float(v, precision=6):
    """Format a finite float cleanly without NaN/Inf or negative zero."""
    val = float(v)
    if not math.isfinite(val):
        raise ValueError(f"Non-finite floating-point value in export geometry: {val!r}")
    if abs(val) < 10.0 ** (-(precision + 1)):
        return "0"
    text = f"{val:.{precision}f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def xml_escape(text):
    return (
        str(text or "")
        .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace('"', "&quot;").replace("'", "&apos;")
    )


def safe_texture_basename(filepath, fallback_name="texture"):
    """Extract a safe, cross-platform texture filename without POSIX/Windows directory paths."""
    raw = str(filepath or "").strip()
    if raw.startswith("//"):
        raw = raw[2:]
    raw = raw.replace("\\", "/")
    base = raw.rsplit("/", 1)[-1].strip() if raw else ""
    if not base or base in (".", ".."):
        clean_fb = re.sub(r"[^A-Za-z0-9._-]+", "_", str(fallback_name or "texture").strip()) or "texture"
        base = clean_fb if "." in clean_fb else f"{clean_fb}.png"
    return base


class IdAllocator:
    """Allocate deterministic, collision-free ASCII XML IDs (safe for CJK, punctuation, and COLLADA target paths)."""

    def __init__(self, *, allow_hyphen=True):
        self._used = set()
        self._allow_hyphen = allow_hyphen

    def _sanitize(self, text, prefix):
        out = []
        for ch in str(text or "").strip():
            if ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ("0" <= ch <= "9") or ch == "_":
                out.append(ch)
            elif ch == "-" and self._allow_hyphen:
                out.append(ch)
            elif ord(ch) > 127:
                out.append(f"u{ord(ch):x}_")
            else:
                out.append("_")
        cleaned = re.sub(r"_+", "_", "".join(out)).strip("_")
        if not cleaned or not (cleaned[0].isalpha() or cleaned[0] == "_"):
            cleaned = f"{prefix}_{cleaned}" if cleaned else prefix
        return cleaned

    def alloc(self, text, prefix="id", suffix=""):
        base = self._sanitize(text, prefix) + suffix
        if base not in self._used:
            self._used.add(base)
            return base
        n = 2
        while f"{base}_{n}" in self._used:
            n += 1
        chosen = f"{base}_{n}"
        self._used.add(chosen)
        return chosen


def resolve_export_path(filepath):
    """Expand Blender ``//`` relative paths, normalize to absolute path, and enforce writable confinement."""
    from . import owned_paths

    raw = os.fspath(filepath)
    if isinstance(raw, bytes):
        raw = os.fsdecode(raw)
    try:
        import bpy
        raw = bpy.path.abspath(raw)
    except Exception:
        pass
    abs_path = os.path.abspath(raw)
    owned_paths.require_writable(abs_path)
    return abs_path


def _cleanup_temp(path):
    from . import owned_paths

    if not path:
        return
    if not owned_paths.unlink(path):
        try:
            if os.path.exists(path):
                os.unlink(path)
        except OSError:
            pass


def atomic_write_and_verify(filepath, write_fn, verify_fn, *, readback_hook=None, label="Export"):
    """Write via an owned sibling temp file, verify BEFORE replacing ``filepath``, and refuse corrupt outputs.

    ``write_fn(temp_path)`` writes the payload to ``temp_path``.
    ``verify_fn(path)`` reads back and returns ``{"verified": bool, "issues": [...], ...}``.
    When ``readback_hook`` is provided (e.g. ``engine_export_files.witness_readback``), the committed file is
    re-verified inside ``readback_hook(filepath, size)`` so staging receipts witness the exact final bytes.
    """
    from . import owned_paths

    parent = os.path.dirname(filepath)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)

    tmp_name = f".angelo-export-{uuid.uuid4().hex[:12]}.tmp"
    tmp_path = owned_paths.create_beside(filepath, tmp_name)
    try:
        write_fn(tmp_path)
        readback = verify_fn(tmp_path)
        if not readback.get("verified"):
            errs = "; ".join(
                i.get("message", i.get("code", "error"))
                for i in (readback.get("issues") or ())
                if i.get("severity") == "error"
            )
            raise ValueError(f"{label} verification failed: {errs or 'invalid output'}")
        from . import shared_replace
        shared_replace.replace(tmp_path, filepath)
        tmp_path = None
    finally:
        if tmp_path is not None:
            _cleanup_temp(tmp_path)

    size = os.path.getsize(filepath)
    if readback_hook is not None:
        with readback_hook(filepath, size):
            readback = verify_fn(filepath)
        if not readback.get("verified"):
            errs = "; ".join(
                i.get("message", i.get("code", "error"))
                for i in (readback.get("issues") or ())
                if i.get("severity") == "error"
            )
            raise ValueError(f"{label} read-back verification failed: {errs or 'invalid output'}")
    readback["bytes"] = size
    return readback, size
