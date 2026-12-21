# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Atomic file-effect rollback wrapper for confined agent scripts (v3.2.0).

Wraps the C++ confinement file-write journal (`_bpy._angelo_guard.begin_file_txn` /
`freeze_file_txn` / `commit_file_txn` / `rollback_file_txn`) so any file overwritten or
created by a failing or `rollback: true` confined script (via Python OR native Blender
writers) is automatically restored/removed, with:
- O(1) APFS `clonefile()` backups on macOS (streaming fallback elsewhere)
- SHA-256 `changed_outside` protection (never clobbers external edits)
- Automatic reload of any affected `bpy.data.images` datablocks on rollback
- Pure-Python `PythonFileTxn` fallback for host unit tests without Blender
"""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import tempfile

from . import shared_replace

DEFAULT_MAX_BACKUP_BYTES = 256 * 1024 * 1024  # 256 MiB


def _native_guard():
    try:
        import _bpy
        guard = getattr(_bpy, "_angelo_guard", None)
        if guard is not None and hasattr(guard, "begin_file_txn"):
            return guard
    except Exception:
        pass
    return None


def native_file_rollback_available() -> bool:
    return _native_guard() is not None


def _reload_affected_images(bpy_module, paths: list[str]) -> list[str]:
    if bpy_module is None or not paths:
        return []
    reloaded: list[str] = []
    try:
        target_set = {os.path.realpath(p) for p in paths if p}
        images = getattr(getattr(bpy_module, "data", None), "images", None) or ()
        for img in images:
            raw = getattr(img, "filepath", "") or ""
            if not raw:
                continue
            try:
                absp = bpy_module.path.abspath(raw)
            except Exception:
                absp = raw
            if os.path.realpath(absp) in target_set:
                try:
                    img.reload()
                    reloaded.append(img.name)
                except Exception:
                    pass
    except Exception:
        pass
    return reloaded


class FileRollbackTransaction:
    """Scoped C++ file-effect rollback transaction for a single confined script run."""

    def __init__(self, *, max_bytes: int = DEFAULT_MAX_BACKUP_BYTES, backup_root: str | None = None):
        self.max_bytes = int(max_bytes)
        self._backup_root = backup_root
        self._backup_dir: str | None = None
        self._active = False
        self._guard = _native_guard()

    @property
    def active(self) -> bool:
        return self._active

    @property
    def native(self) -> bool:
        return self._guard is not None

    def begin(self) -> bool:
        if self._guard is None or self._active:
            return False
        try:
            if getattr(self._guard, "file_txn_active", lambda: False)():
                return False
            # Compute a unique private backup dir path without creating it on disk yet:
            # C++ creates it lazily (0700) only when the script actually modifies an existing file.
            root = self._backup_root or tempfile.gettempdir()
            self._backup_dir = os.path.join(root, f"angelo_file_txn_{os.getpid()}_{secrets.token_hex(8)}")
            self._guard.begin_file_txn(self._backup_dir, max_bytes=self.max_bytes)
            self._active = True
            return True
        except Exception:
            self._cleanup_dir()
            return False

    def freeze(self) -> None:
        if self._active and self._guard is not None and hasattr(self._guard, "freeze_file_txn"):
            try:
                self._guard.freeze_file_txn()
            except Exception:
                pass

    def commit(self) -> dict:
        if not self._active or self._guard is None:
            self._cleanup_dir()
            return {"touched": [], "bytes_backed_up": 0}
        try:
            res = dict(self._guard.commit_file_txn() or {})
        finally:
            self._active = False
            self._cleanup_dir()
        return res

    def rollback(self, *, bpy_module=None) -> dict:
        if not self._active or self._guard is None:
            self._cleanup_dir()
            return {
                "restored": [],
                "removed_created": [],
                "changed_outside": [],
                "failed": [],
                "reloaded_images": [],
                "bytes_backed_up": 0,
            }
        try:
            res = dict(self._guard.rollback_file_txn() or {})
        finally:
            self._active = False
            self._cleanup_dir()
        restored = list(res.get("restored") or [])
        removed = list(res.get("removed_created") or [])
        changed = list(res.get("changed_outside") or [])
        failed = list(res.get("failed") or [])
        reloaded = _reload_affected_images(bpy_module, restored)
        return {
            "restored": restored,
            "removed_created": removed,
            "changed_outside": changed,
            "failed": failed,
            "reloaded_images": reloaded,
            "bytes_backed_up": int(res.get("bytes_backed_up") or 0),
        }

    def ensure_closed(self, *, bpy_module=None) -> None:
        # Fail closed on unhandled exceptions: only an explicit commit() marks the run clean.
        if self._active:
            try:
                self.rollback(bpy_module=bpy_module)
            except Exception:
                self._active = False
                self._cleanup_dir()
        else:
            self._cleanup_dir()

    def _cleanup_dir(self) -> None:
        bdir = self._backup_dir
        self._backup_dir = None
        if bdir and os.path.isdir(bdir):
            shutil.rmtree(bdir, ignore_errors=True)


def has_file_rollback_activity(receipt: dict | None) -> bool:
    if not isinstance(receipt, dict):
        return False
    return bool(
        receipt.get("restored")
        or receipt.get("removed_created")
        or receipt.get("changed_outside")
        or receipt.get("failed")
    )


# ---------------------------------------------------------------------------
# Pure-Python reference mirror for host-side unit testing without Blender
# ---------------------------------------------------------------------------

def _sha256_file(path: str) -> tuple[bool, int, str]:
    if not os.path.isfile(path) or os.path.islink(path):
        return False, 0, ""
    h = hashlib.sha256()
    total = 0
    with shared_replace.open_file(path, nofollow=True) as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
            total += len(chunk)
    return True, total, h.hexdigest()


def _copy_shared_file(src: str, dst: str) -> None:
    with shared_replace.open_file(src, nofollow=True) as sfh, open(dst, "wb") as dfh:
        shutil.copyfileobj(sfh, dfh, 1024 * 1024)


class PythonFileTxn:
    """Pure-Python equivalent of the C++ file rollback journal (for host tests & tools)."""

    def __init__(self, *, max_bytes: int = DEFAULT_MAX_BACKUP_BYTES, backup_root: str | None = None):
        self.max_bytes = int(max_bytes)
        self._backup_dir = tempfile.mkdtemp(prefix="angelo_py_txn_", dir=backup_root)
        self._entries: dict[str, dict] = {}
        self._order: list[str] = []
        self._bytes_backed_up = 0
        self._seq = 0
        self._closed = False

    def before_write(self, path: str) -> None:
        if self._closed:
            raise RuntimeError("PythonFileTxn is already closed")
        canon = os.path.abspath(path)
        if canon in self._entries:
            return
        if os.path.islink(canon):
            self._entries[canon] = {
                "path": canon,
                "existed": True,
                "is_symlink": True,
                "symlink_target": os.readlink(canon),
            }
            self._order.append(canon)
            return
        if not os.path.exists(canon):
            self._entries[canon] = {"path": canon, "existed": False, "is_symlink": False}
            self._order.append(canon)
            return
        if os.path.isdir(canon):
            return
        st = os.stat(canon)
        if self._bytes_backed_up + st.st_size > self.max_bytes:
            raise PermissionError("File rollback backup budget exceeded")
        self._seq += 1
        bak = os.path.join(self._backup_dir, f"bak_{self._seq}.bin")
        _copy_shared_file(canon, bak)
        self._bytes_backed_up += st.st_size
        self._entries[canon] = {
            "path": canon,
            "existed": True,
            "is_symlink": False,
            "backup_path": bak,
            "orig_mode": st.st_mode,
        }
        self._order.append(canon)

    def freeze(self) -> None:
        for entry in self._entries.values():
            if entry.get("is_symlink"):
                continue
            exists, sz, dig = _sha256_file(entry["path"])
            entry["post_frozen"] = True
            entry["post_existed"] = exists
            entry["post_size"] = sz
            entry["post_sha256"] = dig

    def commit(self) -> dict:
        touched = list(self._order)
        bytes_used = self._bytes_backed_up
        self._cleanup()
        return {"touched": touched, "bytes_backed_up": bytes_used}

    def rollback(self) -> dict:
        restored: list[str] = []
        removed: list[str] = []
        changed_outside: list[str] = []
        bytes_used = self._bytes_backed_up
        try:
            for key in reversed(self._order):
                entry = self._entries[key]
                p = entry["path"]
                if entry.get("post_frozen") and not entry.get("is_symlink"):
                    cur_exists, cur_sz, cur_dig = _sha256_file(p)
                    if (
                        cur_exists != entry.get("post_existed")
                        or (cur_exists and (cur_sz != entry.get("post_size") or cur_dig != entry.get("post_sha256")))
                    ):
                        changed_outside.append(p)
                        continue
                if not entry["existed"]:
                    if os.path.lexists(p) and not os.path.isdir(p):
                        os.unlink(p)
                        removed.append(p)
                elif entry.get("is_symlink"):
                    if os.path.lexists(p):
                        os.unlink(p)
                    os.symlink(entry["symlink_target"], p)
                    restored.append(p)
                elif entry.get("backup_path") and os.path.isfile(entry["backup_path"]):
                    tmp = f"{p}.angelo_rb.tmp"
                    _copy_shared_file(entry["backup_path"], tmp)
                    shared_replace.replace(tmp, p)
                    restored.append(p)
        finally:
            self._cleanup()
        return {
            "restored": restored,
            "removed_created": removed,
            "changed_outside": changed_outside,
            "bytes_backed_up": bytes_used,
        }

    def _cleanup(self) -> None:
        self._closed = True
        self._entries.clear()
        self._order.clear()
        if os.path.isdir(self._backup_dir):
            shutil.rmtree(self._backup_dir, ignore_errors=True)
