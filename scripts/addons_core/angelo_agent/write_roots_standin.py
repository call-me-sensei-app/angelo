# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Python stand-in parity for native write-roots allow-list enforcement (doc/angelo/write_roots.rst).

Used by ``script_confinement_hook`` when ``_bpy._angelo_guard`` is absent (host tests and non-native
builds): immutable snapshots per chat and shared (``""``), per-invocation pinning with immediate
narrowing, main-thread live validation for derived/library roots, job-scoped frozen pins for
background writers, identity re-check, base exclusions, inner rules and the 16-entry refusal ring.
No ``bpy``: host-testable.
"""

import os
import stat as _stat
import threading
from typing import NamedTuple

from . import owned_paths, script_confinement
from . import write_roots_policy as policy

FALLBACK_OUTSIDE = "An agent script can only write files inside this chat's work folders."
MAX_REFUSALS = 16
_DIR_OPS = frozenset({"os.mkdir", "os.rmdir", "tempfile.mkdtemp"})
_CHMOD_EVENTS = frozenset({"os.chmod", "shutil.copymode"})


def outside_reason():
    """Agent-facing refusal constant (``script_confinement.OUTSIDE`` once native lands; never names a path)."""
    return getattr(script_confinement, "OUTSIDE", FALLBACK_OUTSIDE)


class _RootEntry(NamedTuple):
    kind: str
    path: str
    key: str
    recursive: bool
    identity: object   # (st_dev, st_ino) or None


class _Pin(NamedTuple):
    call_key: str
    chat_id: str
    entries: tuple     # tuple[_RootEntry, ...]
    clear_epoch: int = 0
    job_scoped: bool = False
    person_job: bool = False


_KIND_ORDER = ("workspace", "temp", "document", "grant", "library", "named", "derived")
_KIND_PRIORITY = {k: i for i, k in enumerate(_KIND_ORDER)}


def _chat_from_call_key(call_key):
    if not isinstance(call_key, str) or not call_key:
        return ""
    return call_key.split("/", 1)[0]


def _validate_root(item, checks):
    if not isinstance(item, tuple) or len(item) != 4:
        raise TypeError("each write root must be (kind, path, recursive, identity)")
    kind, path, recursive, ident = item
    if not isinstance(kind, str) or kind not in policy.ROOT_KINDS:
        raise ValueError("unknown write root kind: %r" % (kind,))
    if not isinstance(path, str) or not path or "\0" in path:
        raise ValueError("write root path must be a non-empty string")
    plat = "win32" if checks.on_windows else policy._platform()
    if not policy._pathmod(plat).isabs(path):
        raise ValueError("write root path must be absolute: %r" % (path,))
    if not isinstance(recursive, bool):
        raise TypeError("write root recursive flag must be a bool")
    if ident is not None and not (
            isinstance(ident, tuple) and len(ident) == 2 and type(ident[0]) is int and type(ident[1]) is int):
        raise TypeError("write root identity must be (st_dev, st_ino) or None")
    return kind, path, recursive, ident


def _split_components(path, sep):
    rest = os.path.splitdrive(path)[1].replace("/", "\\") if sep == "\\" else path
    return [part for part in rest.split(sep) if part]


def _ancestor_chain(resolved, sep, windows):
    """Yield ``(dir_path, dir_identity_or_None, rel_parts_below_dir)`` from immediate parent up to root."""
    clean = resolved.rstrip(sep + "/") if len(resolved) > 1 else resolved
    if windows and len(clean) == 2 and clean[1] == ":":
        clean += "\\"
    parts = []
    current = clean
    while True:
        cut = current.rstrip(sep).rfind(sep)
        if cut < 0 or current.rstrip(sep) == current[:cut + 1].rstrip(sep):
            break
        leaf = current[cut + 1:]
        parent = current[:cut] or sep
        if windows and parent.endswith(":"):
            parent += sep
        if parent == current:
            break
        parts.append(leaf)
        rel = tuple(reversed(parts))
        yield parent, policy.stat_dir_identity(parent), rel
        current = parent


class StandinWriteRoots:
    """Thread-safe stand-in enforcing the native write-roots allow-list contract."""

    def __init__(self, checks, is_confined, refuse, guard_reason, *, home=None, environ=None, platform=None,
                 hidden_attr_fn=None, lstat_fn=None):
        self._checks, self._is_confined, self._refuse, self._guard_reason = checks, is_confined, refuse, guard_reason
        self._home, self._environ = home, environ
        self._platform = platform or ("win32" if checks.on_windows else policy._platform())
        self._windows = self._platform == "win32"
        self._pathext = policy.pathext_suffixes(environ)
        self._hidden_attr_fn, self._lstat = hidden_attr_fn, (lstat_fn or os.lstat)
        self._getcwd, self._fsdecode = os.getcwd, os.fsdecode
        self._isabs = policy._pathmod(self._platform).isabs
        self._o_accmode = getattr(os, "O_ACCMODE", 0x3)
        self._o_waccess = (getattr(os, "O_WRONLY", 1), getattr(os, "O_RDWR", 2))
        self._o_creat = getattr(os, "O_CREAT", 0)
        self._o_wmod = (self._o_creat | getattr(os, "O_TRUNC", 0)
                        | getattr(os, "O_APPEND", 0) | getattr(os, "O_TEMPORARY", 0))
        self._lock = threading.RLock()
        self._active, self._version, self._clear_epoch, self._serial = False, 0, 0, 0
        self._snapshots, self._refusals, self._owned_ids, self._live_verifier = {}, [], set(), None

    def set_live_verifier(self, callback):
        """Register main-thread live verifier ``callback(kind, folder) -> bool`` (refused while confined)."""
        if self._is_confined():
            self._refuse(self._guard_reason, "set_live_verifier")
        if callback is not None and not callable(callback):
            raise TypeError("live verifier must be callable or None")
        with self._lock:
            self._live_verifier = callback

    def flags_write(self, flags):
        """Decode ``os.open`` write/create/truncate flags using the running platform's ``os.O_*`` constants."""
        return isinstance(flags, int) and (
            (flags & self._o_accmode) in self._o_waccess or bool(flags & self._o_wmod)
        )

    def flags_create(self, flags):
        return isinstance(flags, int) and bool(flags & self._o_creat)

    def _raw_path(self, raw, dir_fd):
        if raw is None or isinstance(raw, int):
            return None
        try:
            text = raw if isinstance(raw, str) else self._fsdecode(raw)
        except (TypeError, ValueError):
            return None
        if not text:
            return None
        if self._isabs(text):
            return text
        sep = self._checks.sep
        if dir_fd is not None and dir_fd != -1:
            try:
                base = self._checks.resolve(dir_fd)
            except (OSError, TypeError, ValueError):
                return None
            return (base.rstrip(sep) + sep + text) if base else None
        try:
            return self._getcwd().rstrip(sep) + sep + text
        except OSError:
            return None

    @property
    def active(self):
        return self._active

    def set_write_roots(self, chat_id, roots):
        """Atomically replace ``chat_id``'s snapshot (``""`` for shared roots). Refused while confined."""
        if self._is_confined():
            self._refuse(self._guard_reason, "set_write_roots")
        if not isinstance(chat_id, str):
            raise TypeError("chat_id must be a str")
        built = []
        temps = (policy._TEMP,)
        for item in roots:
            kind, path, recursive, ident = _validate_root(item, self._checks)
            try:
                resolved = self._checks.resolve(path) or path
            except (OSError, TypeError, ValueError):
                resolved = path
            if kind not in policy.EXEMPT_ROOT_KINDS:
                if policy.is_hidden_or_config_base(path, home=self._home, environ=self._environ,
                                                    platform=self._platform, temp_dirs=temps,
                                                    hidden_attr_fn=self._hidden_attr_fn):
                    continue
                cls = policy.base_classification(resolved, home=self._home, environ=self._environ,
                                                 platform=self._platform, temp_dirs=temps,
                                                 hidden_attr_fn=self._hidden_attr_fn, already_real=True)
                if cls in ("hidden", "config"):
                    continue
                if cls == "broad":
                    recursive = False
            elif policy.is_broad_base(resolved, home=self._home, environ=self._environ, platform=self._platform,
                                      temp_dirs=temps, hidden_attr_fn=self._hidden_attr_fn, already_real=True):
                recursive = False
            rkey = self._checks.key(resolved).rstrip(self._checks.sep) or self._checks.sep
            built.append(_RootEntry(kind, resolved, rkey, recursive, ident))
        with self._lock:
            self._snapshots[chat_id] = tuple(built)
            self._active = True
            self._version += 1
            return self._version

    def clear_write_roots(self):
        """Unconditionally drop every published chat and shared snapshot and invalidate live pins."""
        if self._is_confined():
            self._refuse(self._guard_reason, "clear_write_roots")
        with self._lock:
            self._snapshots = {"": ()}
            self._clear_epoch += 1
            self._active = True
            self._version += 1
            return self._version

    def _current_union(self, chat_id):
        with self._lock:
            shared = self._snapshots.get("", ())
            chat = self._snapshots.get(chat_id, ()) if chat_id else ()
        return tuple(sorted(chat + shared, key=lambda e: _KIND_PRIORITY.get(e.kind, 99)))

    def _every_chat_union(self):
        with self._lock:
            combined = [entry for entries in self._snapshots.values() for entry in entries]
        return tuple(sorted(combined, key=lambda e: _KIND_PRIORITY.get(e.kind, 99)))

    def pin(self, call_key=""):
        chat_id = _chat_from_call_key(call_key)
        with self._lock:
            epoch, entries = self._clear_epoch, self._current_union(chat_id)
        return _Pin(call_key if isinstance(call_key, str) else "", chat_id, entries, epoch)

    def freeze_job_pin(self, pin=None, *, person_job=False):
        """Snapshot a job-scoped verified root set at job start; unrelated main-thread edits never touch it."""
        if pin is not None and pin.job_scoped:
            return pin
        is_person = person_job or (pin is None)
        with self._lock:
            epoch, verifier = self._clear_epoch, self._live_verifier
        base = self._every_chat_union() if is_person else self._effective_entries(pin)
        on_main = threading.current_thread() is threading.main_thread()
        verified = tuple(
            e for e in base if not (verifier is not None and e.kind in ("derived", "library")
                                    and (not on_main or not verifier(e.kind, e.path))))
        return _Pin(pin.call_key if pin is not None else "", pin.chat_id if pin is not None else "",
                    verified, epoch, True, is_person)

    def pin_from_stack(self, getframe):
        """Capture the originating ``call_id`` from ``script_confinement.run_confined`` on the stack."""
        call_key = ""
        try:
            frame = getframe(2)
        except ValueError:
            frame = None
        while frame is not None:
            if frame.f_code.co_name == "run_confined" and "call_id" in frame.f_locals:
                candidate = frame.f_locals.get("call_id")
                if isinstance(candidate, str):
                    call_key = candidate
                    break
            frame = frame.f_back
        return self.pin(call_key)

    @staticmethod
    def bind_pin(local, pin, function):
        """Wrap ``function`` so a deferred callback keeps ``pin`` on whichever thread runs it.

        Stand-in limit: calling a deferred callback inside a second confined run temporarily replaces the
        outer pin instead of intersecting both pins (native C ``WritePinScope`` intersects nested pins).
        """
        def pinned_call(*args, **kwargs):
            previous = getattr(local, "write_pin", None)
            local.write_pin = pin
            try:
                return function(*args, **kwargs)
            finally:
                local.write_pin = previous
        return pinned_call

    def _effective_entries(self, pin):
        """Intersect ``pin`` with current snapshot: narrowing applies immediately, widening waits for next entry.

        Stand-in limit: intersecting against the live snapshot means a revoke followed by a later re-grant of
        the exact same folder can restore authority to an older pin (native C ``publish()`` permanently narrows
        live pins in place across publications).
        """
        if pin is None:
            return self._current_union("")
        if pin.job_scoped:
            return pin.entries
        with self._lock:
            if pin.clear_epoch != self._clear_epoch:
                return ()
        current = self._current_union(pin.chat_id)
        if not pin.entries or not current:
            return ()
        by_key = {}
        for entry in current:
            by_key.setdefault((entry.key, entry.identity), []).append(entry)
            if entry.identity is None:
                by_key.setdefault((entry.key, None), []).append(entry)
        effective = []
        for entry in pin.entries:
            matches = by_key.get((entry.key, entry.identity))
            if not matches and entry.identity is None:
                matches = [c for c in current if c.key == entry.key]
            if not matches:
                continue   # Revoked (narrowed) since pin -> dropped immediately.
            rec = entry.recursive and any(c.recursive for c in matches)
            effective.append(_RootEntry(entry.kind, entry.path, entry.key, rec, entry.identity))
        return tuple(effective)

    def _validated_roots(self, entries):
        """Re-check folder identity on disk; admit missing folders only once created inside a recursive root."""
        existing = []
        missing = []
        for entry in entries:
            if entry.identity is not None:
                live = policy.stat_dir_identity(entry.path)
                if live == entry.identity:
                    existing.append((entry, live))
            else:
                missing.append(entry)
        if not missing:
            return existing
        recursive_ids = {live for entry, live in existing if entry.recursive}
        for entry in missing:
            live = policy.stat_dir_identity(entry.path)
            if live is None:
                continue
            for _parent, parent_id, _rel in _ancestor_chain(entry.path, self._checks.sep, self._windows):
                if parent_id in recursive_ids:
                    existing.append((entry, live))
                    if entry.recursive:
                        recursive_ids.add(live)
                    break
        return existing

    def _owned(self, path):
        if owned_paths.owned(path) and owned_paths._OWNED is not None:
            return True
        try:
            st = os.lstat(path)
        except OSError:
            return False
        return (st.st_dev, st.st_ino) in self._owned_ids

    def _record_refusal(self, call_key, folder, ident, grantable, recursive):
        chat = _chat_from_call_key(call_key)
        with self._lock:
            self._serial += 1
            entry = (self._serial, call_key, folder, ident, bool(grantable), bool(recursive))
            self._refusals = [
                item for item in self._refusals
                if not (_chat_from_call_key(item[1]) == chat and item[2] == folder and item[4] == bool(grantable))
            ][-(MAX_REFUSALS - 1):] + [entry]

    def writes_refused(self):
        """Return the last 16 write refusals (latest last). Refused while confined."""
        if self._is_confined():
            self._refuse(self._guard_reason, "writes_refused")
        with self._lock:
            return list(self._refusals)

    def _refusal_folder_and_flags(self, resolved, *, inner_blocked, event, mode=None, is_create=False, raw_path=None):
        is_dir_op = event in _DIR_OPS
        is_chmod = event in _CHMOD_EVENTS
        is_remove = event == "os.remove"
        if is_dir_op and os.path.isdir(resolved):
            folder = resolved
        else:
            folder = policy.nearest_existing_dir(resolved, platform=self._platform) or os.path.dirname(resolved)
        ident = policy.stat_dir_identity(folder) if folder else None
        if inner_blocked or not folder:
            return folder or "", ident, False, False
        cls = policy.base_classification(folder, home=self._home, environ=self._environ,
                                         platform=self._platform, temp_dirs=(policy._TEMP,),
                                         hidden_attr_fn=self._hidden_attr_fn)
        if cls in ("hidden", "config"):
            return folder, ident, False, False
        res_key, dir_key = policy._norm_key(resolved, self._platform), policy._norm_key(folder, self._platform)
        if policy._within_key(res_key, dir_key, self._platform):
            rel = _split_components(resolved, self._checks.sep)[len(_split_components(folder, self._checks.sep)):]
        else:
            rel = _split_components(os.path.basename(resolved), self._checks.sep)
        if policy.inner_rule_refusal(rel, resolved, root_path=folder, root_id=ident, raw_path=raw_path,
                                     mode=mode, is_create=is_create, is_chmod=is_chmod,
                                     is_dir_op=is_dir_op, is_remove=is_remove, windows=self._windows,
                                     owned_check=self._owned, pathext=self._pathext,
                                     hidden_attr_fn=self._hidden_attr_fn, lstat_fn=self._lstat):
            return folder, ident, False, False
        return folder, ident, True, (cls != "broad")

    def _is_null_device_write(self, resolved, event, raw_path):
        if event not in ("open", "os.open", "io.open"):
            return False
        try:
            if raw_path and raw_path != resolved and _stat.S_ISLNK(self._lstat(raw_path).st_mode):
                return False
            if self._windows:
                return self._checks.key(resolved) in (r"\\.\nul", "nul")
            return resolved == "/dev/null" and _stat.S_ISCHR(self._lstat("/dev/null").st_mode)
        except OSError:
            return False

    def evaluate_write(self, resolved, *, event="open", pin=None, mode=None, is_create=False, record=True,
                       raw_path=None, raw=None, dir_fd=None):
        """Return ``'outside'`` when allow-list or inner rules refuse writing ``resolved``, else ``None``."""
        if not self._active:
            return None
        call_key = pin.call_key if pin is not None else ""
        if raw_path is None and raw is not None:
            raw_path = self._raw_path(raw, dir_fd)
        if self._is_null_device_write(resolved, event, raw_path):
            return None
        if event in ("os.link", "os.symlink", "_winapi.CreateJunction"):
            if record:
                folder, ident, _g, _r = self._refusal_folder_and_flags(resolved, inner_blocked=True, event=event)
                self._record_refusal(call_key, folder, ident, False, False)
            return "outside"
        entries = self._effective_entries(pin)
        valid = self._validated_roots(entries)
        by_id = {}
        for entry, live_id in valid:
            by_id.setdefault(live_id, []).append(entry)

        is_dir_op = event in _DIR_OPS
        is_chmod = event in _CHMOD_EVENTS
        is_remove = event == "os.remove"
        job_frozen = pin is not None and pin.job_scoped
        on_main = threading.current_thread() is threading.main_thread()
        with self._lock:
            verifier = self._live_verifier
        matched_rel, matched_root, matched_root_id = None, None, None
        chain = list(_ancestor_chain(resolved, self._checks.sep, self._windows))
        if event in ("open", "os.open", "io.open") and os.path.isdir(resolved):
            chain.insert(0, (resolved, policy.stat_dir_identity(resolved), ()))
        for _parent, parent_id, rel in chain:
            roots_here = by_id.get(parent_id)
            if not roots_here:
                continue
            depth = len(rel)
            chosen = None
            for root in roots_here:
                if not (root.recursive or depth <= 1):
                    continue
                if not job_frozen and verifier is not None and root.kind in ("derived", "library"):
                    if not on_main or not verifier(root.kind, root.path):
                        continue
                chosen = root
                break
            if chosen is not None:
                matched_rel, matched_root, matched_root_id = rel, chosen, parent_id
                break

        if matched_rel is None:
            if record:
                folder, ident, grantable, recursive = self._refusal_folder_and_flags(
                    resolved, inner_blocked=False, event=event, mode=mode, is_create=is_create, raw_path=raw_path)
                self._record_refusal(call_key, folder, ident, grantable, recursive)
            return "outside"
        raw_reason = policy.raw_path_refusal(
            raw_path, resolved, root_id=matched_root_id, own_root=(matched_root.kind in policy.EXEMPT_ROOT_KINDS),
            windows=self._windows, pathext=self._pathext, lstat_fn=self._lstat, hidden_attr_fn=self._hidden_attr_fn)
        inner = raw_reason or policy.inner_rule_refusal(
            matched_rel, resolved, root_path=matched_root.path, root_id=matched_root_id, raw_path=raw_path,
            mode=mode, is_create=is_create, is_chmod=is_chmod, is_dir_op=is_dir_op, is_remove=is_remove,
            windows=self._windows, owned_check=self._owned, pathext=self._pathext,
            hidden_attr_fn=self._hidden_attr_fn, lstat_fn=self._lstat)
        if inner is not None:
            if record:
                folder, ident, _g, _r = self._refusal_folder_and_flags(
                    resolved, inner_blocked=True, event=event, mode=mode, is_create=is_create, raw_path=raw_path)
                self._record_refusal(call_key, folder, ident, False, False)
            return "outside"
        return None

    def check_write(self, resolved, event, pin=None, mode=None, *, is_create=False, raw=None, dir_fd=None,
                    raw_path=None):
        verdict = self.evaluate_write(resolved, event=event, pin=pin, mode=mode, is_create=is_create, record=True,
                                      raw_path=raw_path, raw=raw, dir_fd=dir_fd)
        if verdict == "outside":
            self._refuse(outside_reason(), "")

    def judge_path(self, path, write=True, *, chat_id=""):
        """Direct contract helper ``judge_path(path, write=True) -> 'outside' | None`` (non-recording)."""
        if not write or not self._active:
            return None
        try:
            resolved = self._checks.resolve(path)
        except (OSError, TypeError, ValueError):
            return "outside"
        if resolved is None:
            return None
        pin = self.pin(chat_id + "/judge" if chat_id else "")
        return self.evaluate_write(resolved, event="open", pin=pin, record=False)
