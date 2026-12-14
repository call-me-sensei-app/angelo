# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Inner-rule and hidden-file removal checks for confined-script write roots (doc/angelo/write_roots.rst).

Split from ``write_roots_policy`` to keep every module under 500 lines. Re-exported by ``write_roots_policy``
so callers import ``inner_rule_refusal``, ``is_removable_hidden``, and ``raw_path_refusal`` from one place.

Standard library only; no ``bpy``.
"""

import ntpath
import os
import posixpath
import stat
import sys
from pathlib import Path

from . import write_roots_policy as _policy


def _is_link_stat(st, *, windows=False):
    if st is None:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(windows and (getattr(st, "st_file_attributes", 0) & 0x400))  # FILE_ATTRIBUTE_REPARSE_POINT


def _is_bundle_part(part):
    folded = _policy.fold_name(part.split(":", 1)[0], strip_trailing=True)
    dot = folded.rfind(".")
    return dot >= 0 and folded[dot:] in _policy._BUNDLE_SUFFIXES


def _iter_raw_prefixes(raw_path, windows):
    """Yield ``(prefix_path, component)`` left-to-right without normalizing away ``..`` or links."""
    text = str(raw_path)
    if windows:
        clean = _policy._strip_win_verbatim(text.replace("/", "\\"))
        drive, rest = ntpath.splitdrive(clean)
        cur = drive.rstrip("\\")
        for part in (p for p in rest.split("\\") if p and p != "."):
            cur = (cur + "\\" + part) if cur else ("\\" + part)
            yield cur, part
        return
    cur = ""
    for part in (p for p in text.split("/") if p and p != "."):
        cur = cur + "/" + part
        yield cur, part


def _matched_root_entry(prefix, *, root_id, root_key, windows, lstat_fn):
    try:
        st = lstat_fn(prefix)
    except OSError:
        return None
    if _is_link_stat(st, windows=windows) or not stat.S_ISDIR(st.st_mode):
        return None
    if root_id is not None:
        return st if (st.st_dev, st.st_ino) == root_id else None
    plat = "win32" if windows else "posix"
    return st if root_key is not None and _policy._norm_key(prefix, plat) == root_key else None


def is_removable_hidden(full_path, *, raw_path=None, root_path=None, root_id=None, windows=False,
                        lstat_fn=os.lstat):
    """True when ``full_path`` is a hidden regular file allowed to be unlinked (MUST-4).

    Requires: regular file (not a link or directory), non-executable, single hard link (``st_nlink == 1``),
    and no symlink/reparse point or ``..`` traversed from the matched root to the file.
    """
    target = raw_path or full_path
    if not target or not full_path:
        return False
    try:
        leaf_st = lstat_fn(target)
    except OSError:
        return False
    if _is_link_stat(leaf_st, windows=windows) or not stat.S_ISREG(leaf_st.st_mode):
        return False
    if (not windows and (leaf_st.st_mode & 0o111)) or leaf_st.st_nlink != 1:
        return False
    if raw_path and raw_path != full_path:
        try:
            resolved_st = lstat_fn(full_path)
        except OSError:
            return False
        if (resolved_st.st_dev, resolved_st.st_ino) != (leaf_st.st_dev, leaf_st.st_ino):
            return False
    if root_id is None and not root_path:
        return True
    plat = "win32" if windows else "posix"
    root_key = _policy._norm_key(root_path, plat) if root_path else None
    entered = False
    for prefix, part in _iter_raw_prefixes(target, windows):
        if entered:
            if part == "..":
                return False
            try:
                st = lstat_fn(prefix)
            except OSError:
                return False
            if _is_link_stat(st, windows=windows):
                return False
        elif _matched_root_entry(prefix, root_id=root_id, root_key=root_key, windows=windows, lstat_fn=lstat_fn):
            entered = True
    return entered


def _check_parent_part(prefix, part, *, windows, pathext, check_attr, check_code=True):
    if _policy.is_hidden_name(part):
        return "hidden"
    if _policy.is_git_entry(part):
        return "git"
    if check_code and (_is_bundle_part(part) or _policy.is_code_suffix(part, pathext=pathext)):
        return "code_suffix"
    if windows and not _policy._is_fs_root(_policy._norm_key(prefix, "win32"), "win32") and check_attr(prefix):
        return "hidden"
    return None


def has_raw_hidden_component(path, platform):
    """True if any raw component (without collapsing ``..``) is a hidden name (OP1-10)."""
    for _prefix, part in _iter_raw_prefixes(str(path), platform == "win32"):
        if _policy.is_hidden_name(part):
            return True
    return False


def path_spellings(path, platform):
    """Return un-dereferenced spelled path, intermediate symlink hop expansions, and resolved path (OP1-10)."""
    raw = str(path)
    pm = _policy._pathmod(platform)
    out, seen = [], set()

    def emit(item):
        if item and item not in seen:
            seen.add(item)
            out.append(item)

    emit(raw)
    norm = pm.normpath(raw)
    emit(norm)
    if platform == sys.platform:
        windows = platform == "win32"
        cur, visited = norm, {norm}
        for _ in range(40):
            prefixes = list(_iter_raw_prefixes(cur, windows))
            expanded = None
            for idx, (prefix, _part) in enumerate(prefixes):
                try:
                    st = os.lstat(prefix)
                except OSError:
                    break
                if _is_link_stat(st, windows=windows):
                    try:
                        target = os.readlink(prefix)
                    except OSError:
                        break
                    if not pm.isabs(target):
                        target = pm.join(pm.dirname(prefix), target)
                    rest = [part for _pre, part in prefixes[idx + 1:]]
                    joined = pm.join(target, *rest) if rest else target
                    emit(joined)
                    expanded = pm.normpath(joined)
                    emit(expanded)
                    break
            if not expanded or expanded in visited:
                break
            visited.add(expanded)
            cur = expanded
    emit(_policy._real_path(raw, platform))
    return tuple(out)


def read_xdg_user_dirs(config_dir, home_real):
    """Read XDG_DOCUMENTS_DIR / XDG_DESKTOP_DIR / XDG_DOWNLOAD_DIR literally (matching write_bases.cc)."""
    if sys.platform in ("win32", "darwin") or not config_dir:
        return ()
    target = posixpath.join(config_dir, "user-dirs.dirs")
    try:
        text = Path(target).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ()
    found = []
    wanted = ("XDG_DOCUMENTS_DIR", "XDG_DESKTOP_DIR", "XDG_DOWNLOAD_DIR")
    for line in text.splitlines():
        key, sep, rest = line.partition("=")
        if not sep or key not in wanted or not rest.startswith('"'):
            continue
        rest = rest[1:]
        prefix = home_real if rest.startswith("$HOME/") else ""
        if prefix:
            rest = rest[5:]
        chars, idx = [], 0
        while idx < len(rest):
            ch = rest[idx]
            if ch == '"':
                candidate = prefix + "".join(chars)
                if posixpath.isabs(candidate):
                    found.append(candidate)
                break
            if ch == "\\" and idx + 1 < len(rest):
                idx += 1
                ch = rest[idx]
            chars.append(ch)
            idx += 1
    return tuple(found)


def capture_windows_known_folders():
    """Capture Windows Profile/Documents/Desktop/Downloads via SHGetKnownFolderPath once at import (OP1-22)."""
    if sys.platform != "win32":
        return ()
    try:
        import ctypes
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        guids = (
            (0x5E6C858F, 0x0E22, 0x4760, (0x9A, 0xFE, 0xEA, 0x33, 0x17, 0xB6, 0x71, 0x73)),  # Profile
            (0xFDD39AD0, 0x238F, 0x46AF, (0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7)),  # Documents
            (0xB4BFCC3A, 0xDB2C, 0x424C, (0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41)),  # Desktop
            (0x374DE290, 0x123F, 0x4565, (0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B)),  # Downloads
        )
        shell32 = ctypes.WinDLL("shell32", use_last_error=False)
        ole32 = ctypes.WinDLL("ole32", use_last_error=False)
        sh_get = shell32.SHGetKnownFolderPath
        sh_get.argtypes = [ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(wintypes.LPWSTR)]
        sh_get.restype = ctypes.c_long
        co_free = ole32.CoTaskMemFree
        co_free.argtypes = [ctypes.c_void_p]
        found = []
        for d1, d2, d3, d4 in guids:
            guid = _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))
            out = wintypes.LPWSTR()
            try:
                if sh_get(ctypes.byref(guid), 0x00004000, None, ctypes.byref(out)) == 0 and out.value:
                    found.append(out.value)
            finally:
                ptr = ctypes.cast(out, ctypes.c_void_p).value
                if ptr:
                    co_free(ptr)
        return tuple(found)
    except Exception:  # noqa: BLE001
        return ()


def raw_path_refusal(raw_path, resolved_path, *, root_id=None, own_root=False, windows=False, pathext=(),
                     lstat_fn=os.lstat, hidden_attr_fn=None):
    """Catch hidden/git/code link leaves or hidden parent dirs dereferenced away in ``resolved_path``."""
    if not raw_path or raw_path == resolved_path:
        return None
    check_attr = hidden_attr_fn if hidden_attr_fn is not None else _policy._windows_hidden_attr
    prefixes = list(_iter_raw_prefixes(raw_path, windows))
    if not prefixes:
        return None
    leaf_path, leaf_name = prefixes[-1]
    try:
        leaf_st = lstat_fn(leaf_path)
    except OSError:
        leaf_st = None
    if _is_link_stat(leaf_st, windows=windows):
        if reason := _check_parent_part(leaf_path, leaf_name, windows=windows, pathext=pathext, check_attr=check_attr):
            return reason
    entered = False
    for prefix, part in prefixes[:-1]:
        if entered:
            if reason := _check_parent_part(prefix, part, windows=windows, pathext=pathext, check_attr=check_attr):
                return reason
            continue
        if root_id is not None and _matched_root_entry(
                prefix, root_id=root_id, root_key=None, windows=windows, lstat_fn=lstat_fn):
            entered = True
            continue
        try:
            st = lstat_fn(prefix)
        except OSError:
            st = None
        is_link = _is_link_stat(st, windows=windows)
        if not own_root or is_link:
            if reason := _check_parent_part(prefix, part, windows=windows, pathext=pathext, check_attr=check_attr,
                                            check_code=is_link):
                return reason
    if not entered:
        for prefix, part in prefixes[:-1]:
            if reason := _check_parent_part(prefix, part, windows=windows, pathext=pathext, check_attr=check_attr,
                                            check_code=False):
                return reason
    return None


def inner_rule_refusal(rel_parts, full_path, *, root_path=None, root_id=None, raw_path=None,
                       mode=None, is_create=False, is_chmod=False, is_dir_op=False, is_remove=False,
                       windows=False, owned_check=None, pathext=(), hidden_attr_fn=None, lstat_fn=os.lstat):
    """Check inner rules inside an allowed root. Returns a reason tag or None if allowed."""
    clean_parts = [part for part in rel_parts if part not in ("", ".")]
    if not clean_parts:
        return None
    parents, leaf = clean_parts[:-1], clean_parts[-1]
    check_attr = hidden_attr_fn if hidden_attr_fn is not None else _policy._windows_hidden_attr
    for part in parents:
        if _policy.is_hidden_name(part):
            return "hidden"
        if _policy.is_git_entry(part):
            return "git"
        if _is_bundle_part(part) or _policy.is_code_suffix(part, pathext=pathext):
            return "code_suffix"
    if windows and root_path and parents:
        cur = _policy._strip_win_verbatim(str(root_path).replace("/", "\\")).rstrip("\\")
        for part in parents:
            cur = (cur + "\\" + part) if cur else ("\\" + part)
            if not _policy._is_fs_root(_policy._norm_key(cur, "win32"), "win32") and check_attr(cur):
                return "hidden"
    if _policy.is_git_entry(leaf):
        return "git"
    if _is_bundle_part(leaf) or _policy.is_code_suffix(leaf, pathext=pathext):
        return "code_suffix"
    leaf_win_hidden = bool(
        windows and full_path and not _policy._is_fs_root(_policy._norm_key(full_path, "win32"), "win32")
        and check_attr(full_path)
    )
    if _policy.is_hidden_name(leaf) or leaf_win_hidden:
        if is_remove and is_removable_hidden(full_path, raw_path=raw_path, root_path=root_path,
                                             root_id=root_id, windows=windows, lstat_fn=lstat_fn):
            return None
        return "hidden"
    if not is_dir_op and not windows:
        if is_chmod and mode is not None and (mode & 0o111):
            try:
                st = lstat_fn(full_path)
            except OSError:
                st = None
            if st is None or not stat.S_ISDIR(st.st_mode):
                return "executable"
        if is_create and mode is not None and (mode & 0o111):
            return "executable"
    if full_path:
        try:
            st = lstat_fn(full_path)
        except OSError:
            st = None
        if st is not None and stat.S_ISREG(st.st_mode):
            if not windows and (st.st_mode & 0o111):
                return "executable"
            if st.st_nlink > 1 and not (owned_check is not None and owned_check(full_path)):
                return "hard_link"
    return None
