# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Consent-guarded persistence for default and per-project save folders (pure Python, no bpy).

Authority boundaries:
* Never trusts scene custom properties (``scene["angelo_project_folder"]``) or chat JSON for workspace authority:
  a malicious ``.blend`` file or confined script could set those.
* Persists human-confirmed folders in ``<state_dir>/project-folders.json`` (owner-only 0o600, atomic replace)
  keyed by ``"default"`` and ``"overrides"`` (``blend:<sha256>`` or ``chat:<chat_id>``).
* Mirrors every saved entry's ``sha256(real, device, inode)`` into C's ``grant_authority.CONTEXT_FOLDERS`` ledger
  (under ``project_folder/<slot>``) and vouches available folders with ``owned_paths.vouch_project_folder``.
* Writes are ``grant_guard.entry`` functions; reads verify against the C ledger and fail closed on tampering.
"""

import hashlib
import json
import os
import stat
import sys
import threading
import time
from pathlib import Path

from . import grant_authority, grant_guard, owned_paths, shared_replace

NAME = "project-folders.json"
VERSION = 1
MAX_FILE_BYTES = 1024 * 1024
MAX_OVERRIDES = 256
LEDGER_PREFIX = "project_folder/"

_STORES = {}
_STORES_LOCK = threading.Lock()


def scope_key(*, blend_path="", chat_id=""):
    """Stable per-project override key: saved ``.blend`` real path hash first, else unsaved chat id."""
    btext = str(blend_path or "").strip()
    if btext:
        try:
            real = os.path.realpath(btext)
        except OSError:
            real = os.path.abspath(btext)
        return "blend:" + hashlib.sha256(os.path.normcase(real).encode("utf-8", errors="surrogateescape")).hexdigest()[:32]
    cid = str(chat_id or "").strip()
    if cid and "/" not in cid and "\\" not in cid:
        return "chat:" + cid[:64]
    return ""


def _ledger_key(slot):
    return LEDGER_PREFIX + str(slot)


def _record_digest(record):
    payload = json.dumps({
        "real": str(record.get("real") or ""),
        "device": int(record.get("device") or 0),
        "inode": int(record.get("inode") or 0),
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _valid_record(rec):
    if not isinstance(rec, dict):
        return False
    path = rec.get("path")
    real = rec.get("real")
    dev = rec.get("device")
    ino = rec.get("inode")
    return (
        isinstance(path, str) and bool(path.strip()) and "\0" not in path
        and isinstance(real, str) and bool(real.strip()) and "\0" not in real
        and type(dev) is int and dev >= 0
        and type(ino) is int and ino >= 0
    )


def _stat_record(resolved_path):
    p = Path(resolved_path)
    real = str(p.resolve(strict=True))
    st = os.stat(real)
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError("Chosen project folder is not a directory")
    return {
        "path": str(p),
        "real": real,
        "device": int(getattr(st, "st_dev", 0) or 0),
        "inode": int(getattr(st, "st_ino", 0) or 0),
        "at": round(time.time(), 3),
    }


def _live_identity_matches(record):
    """When the recorded folder currently exists on disk, confirm it is still the same directory (not swapped)."""
    real = record.get("real") or ""
    if not real or not os.path.exists(real):
        return True  # Unmounted drive / missing folder: let check_available() pause & report drive_unavailable!
    try:
        linfo = os.lstat(real)
        if stat.S_ISLNK(linfo.st_mode) or not stat.S_ISDIR(linfo.st_mode):
            return False
        live_real = os.path.realpath(real)
        if os.path.normcase(live_real) != os.path.normcase(real):
            return False
        saved_ino = int(record.get("inode") or 0)
        saved_dev = int(record.get("device") or 0)
        if saved_ino and getattr(linfo, "st_ino", 0):
            if int(linfo.st_ino) != saved_ino:
                return False
            # On macOS st_dev can change when an external SSD remounts; compare st_dev on Linux/Windows.
            if sys.platform != "darwin" and saved_dev and int(getattr(linfo, "st_dev", 0) or 0) != saved_dev:
                return False
    except OSError:
        return True
    return True


class ProjectFolderStore:
    """Private consent-guarded store for default project folder & per-project overrides."""

    def __init__(self, state_directory):
        self.directory = Path(state_directory)
        self.path = self.directory / NAME
        self._lock = threading.RLock()
        self._default, self._overrides, self._pairs = self._load()
        self._mirrored = False
        self._mirror()

    def _load(self):
        try:
            info = os.lstat(self.path)
            if info.st_size > MAX_FILE_BYTES or not stat.S_ISREG(info.st_mode):
                return None, {}, []
            raw = json.loads(shared_replace.read_bytes(self.path).decode("utf-8"))
        except (OSError, ValueError, UnicodeError):
            return None, {}, []
        if not isinstance(raw, dict) or raw.get("version") != VERSION:
            return None, {}, []
        default = raw.get("default") if _valid_record(raw.get("default")) else None
        overrides = {}
        pairs = []
        if default is not None:
            pairs.append((_ledger_key("default"), _record_digest(default)))
        raw_ov = raw.get("overrides") if isinstance(raw.get("overrides"), dict) else {}
        for key, rec in list(raw_ov.items())[:MAX_OVERRIDES]:
            if isinstance(key, str) and key and "/" not in key and _valid_record(rec):
                overrides[key] = dict(rec)
                pairs.append((_ledger_key(key), _record_digest(rec)))
        return (dict(default) if default else None), overrides, pairs

    def _mirror(self):
        with self._lock:
            if self._mirrored or grant_guard.inside_agent_code():
                return self._mirrored
            ok = grant_authority.mirror(grant_authority.CONTEXT_FOLDERS, self._pairs)
            self._mirrored = bool(ok)
            if self._mirrored:
                # Vouch saved startup folders in C before any agent script region starts.
                if self._default and os.path.isdir(self._default["real"]) and _live_identity_matches(self._default):
                    owned_paths.vouch_project_folder(self._default["real"])
                for rec in self._overrides.values():
                    if os.path.isdir(rec["real"]) and _live_identity_matches(rec):
                        owned_paths.vouch_project_folder(rec["real"])
            return self._mirrored

    def _verified(self, slot, record):
        if record is None:
            return None
        if not self._mirrored:
            self._mirror()
        if not self._mirrored:
            return None
        expected = _record_digest(record)
        held = grant_authority.value(grant_authority.CONTEXT_FOLDERS, _ledger_key(slot))
        if held is not None and held != expected:
            return None
        if held is None and grant_authority.available():
            return None
        if not _live_identity_matches(record):
            return None
        return record

    def _save(self):
        import secrets
        payload = {
            "version": VERSION,
            "default": self._default,
            "overrides": self._overrides,
        }
        owned_paths.require_writable(self.directory).mkdir(parents=True, exist_ok=True, mode=0o700)
        data = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
        tmp = self.directory / f".{NAME}.{secrets.token_hex(6)}.tmp"
        fd = os.open(
            owned_paths.require_writable(tmp),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0),
            0o600,
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            shared_replace.replace(tmp, self.path)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def get_default(self):
        with self._lock:
            rec = self._verified("default", self._default)
            return rec["real"] if rec else ""

    def get_override(self, *, blend_path="", chat_id=""):
        with self._lock:
            if blend_path:
                bkey = scope_key(blend_path=blend_path)
                rec = self._verified(bkey, self._overrides.get(bkey))
                if rec:
                    return rec["real"]
            if chat_id:
                ckey = scope_key(chat_id=chat_id)
                rec = self._verified(ckey, self._overrides.get(ckey))
                if rec:
                    return rec["real"]
            return ""

    def sync_startup_default(self, prefs_default):
        """Adopt a pre-existing Preferences default folder at startup (only before any script runs)."""
        text = str(prefs_default or "").strip()
        if not text or grant_guard.inside_agent_code():
            return False
        with self._lock:
            if not self._mirrored:
                self._mirror()
            if self._default is not None:
                return False
            if not os.path.isdir(text):
                return False
            try:
                rec = _stat_record(text)
            except (OSError, ValueError):
                return False
            if not owned_paths.vouch_project_folder(rec["real"]):
                return False
            if not grant_authority.mirror(grant_authority.CONTEXT_FOLDERS, [(_ledger_key("default"), _record_digest(rec))]):
                owned_paths.unvouch_project_folder(rec["real"])
                return False
            self._default = rec
            try:
                self._save()
            except OSError:
                pass
            return True

    def set_default(self, resolved_path):
        with self._lock:
            if not self._mirrored and not self._mirror():
                raise PermissionError("Project folder store could not mirror into grant authority")
            rec = _stat_record(resolved_path)
            if not owned_paths.vouch_project_folder(rec["real"]):
                raise PermissionError("Project folder was not confirmed by your file browser pick")
            digest = _record_digest(rec)
            try:
                grant_authority.record(grant_authority.CONTEXT_FOLDERS, _ledger_key("default"), digest)
            except PermissionError:
                owned_paths.unvouch_project_folder(rec["real"])
                raise
            old = self._default
            self._default = rec
            try:
                self._save()
            except OSError:
                self._default = old
                if old:
                    grant_authority.record(grant_authority.CONTEXT_FOLDERS, _ledger_key("default"), _record_digest(old))
                else:
                    grant_authority.forget(grant_authority.CONTEXT_FOLDERS, _ledger_key("default"))
                owned_paths.unvouch_project_folder(rec["real"])
                raise
            if old and old["real"] != rec["real"] and not self._in_use(old["real"]):
                owned_paths.unvouch_project_folder(old["real"])
            return rec["real"]

    def clear_default(self):
        with self._lock:
            old = self._default
            self._default = None
            grant_authority.forget(grant_authority.CONTEXT_FOLDERS, _ledger_key("default"))
            try:
                self._save()
            except OSError:
                pass
            if old and not self._in_use(old["real"]):
                owned_paths.unvouch_project_folder(old["real"])

    def set_override(self, resolved_path, *, blend_path="", chat_id=""):
        slot = scope_key(blend_path=blend_path, chat_id=chat_id)
        if not slot:
            raise ValueError("No active document or chat to attach a project folder override to")
        with self._lock:
            if not self._mirrored and not self._mirror():
                raise PermissionError("Project folder store could not mirror into grant authority")
            rec = _stat_record(resolved_path)
            if not owned_paths.vouch_project_folder(rec["real"]):
                raise PermissionError("Project folder was not confirmed by your file browser pick")
            digest = _record_digest(rec)
            try:
                grant_authority.record(grant_authority.CONTEXT_FOLDERS, _ledger_key(slot), digest)
            except PermissionError:
                owned_paths.unvouch_project_folder(rec["real"])
                raise
            old = self._overrides.get(slot)
            self._overrides[slot] = rec
            while len(self._overrides) > MAX_OVERRIDES:
                oldest_k = next(iter(self._overrides))
                evicted = self._overrides.pop(oldest_k)
                grant_authority.forget(grant_authority.CONTEXT_FOLDERS, _ledger_key(oldest_k))
                if not self._in_use(evicted["real"]):
                    owned_paths.unvouch_project_folder(evicted["real"])
            try:
                self._save()
            except OSError:
                if old is None:
                    self._overrides.pop(slot, None)
                    grant_authority.forget(grant_authority.CONTEXT_FOLDERS, _ledger_key(slot))
                else:
                    self._overrides[slot] = old
                    grant_authority.record(grant_authority.CONTEXT_FOLDERS, _ledger_key(slot), _record_digest(old))
                owned_paths.unvouch_project_folder(rec["real"])
                raise
            if old and old["real"] != rec["real"] and not self._in_use(old["real"]):
                owned_paths.unvouch_project_folder(old["real"])
            return rec["real"]

    def clear_override(self, *, blend_path="", chat_id=""):
        with self._lock:
            removed = []
            for slot in filter(None, (
                scope_key(blend_path=blend_path) if blend_path else "",
                scope_key(chat_id=chat_id) if chat_id else "",
            )):
                old = self._overrides.pop(slot, None)
                grant_authority.forget(grant_authority.CONTEXT_FOLDERS, _ledger_key(slot))
                if old is not None:
                    removed.append(old)
            if removed:
                try:
                    self._save()
                except OSError:
                    pass
                for old in removed:
                    if not self._in_use(old["real"]):
                        owned_paths.unvouch_project_folder(old["real"])

    def _in_use(self, real):
        if self._default and self._default["real"] == real:
            return True
        return any(rec["real"] == real for rec in self._overrides.values())


ProjectFolderStore.set_default = grant_guard.entry(ProjectFolderStore.set_default)
ProjectFolderStore.set_override = grant_guard.entry(ProjectFolderStore.set_override)


def store(state_directory):
    key = str(Path(state_directory))
    with _STORES_LOCK:
        found = _STORES.get(key)
        if found is None:
            found = _STORES[key] = ProjectFolderStore(state_directory)
        return found


def reset_for_tests():
    with _STORES_LOCK:
        _STORES.clear()
