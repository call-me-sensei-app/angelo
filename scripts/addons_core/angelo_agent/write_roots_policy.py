# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared allow-list policy for confined-script write roots (doc/angelo/write_roots.rst).

Used by both the write-roots collector (``write_roots``) and the Python stand-in
(``write_roots_standin`` / ``script_confinement_hook``) so host tests and non-native runs enforce the
exact same base exclusions, inner rules and person-named path extraction as the native contract.

Standard library only; no ``bpy``.
"""

import ntpath
import os
import posixpath
import re
import stat
import sys
import tempfile
import unicodedata

ROOT_KINDS = frozenset({"workspace", "document", "grant", "temp", "named", "derived", "library"})
EXEMPT_ROOT_KINDS = frozenset({"workspace", "temp"})

# Captured once at import, as ``context_folder_roots`` does, so an agent script mutating
# ``os.environ`` later cannot move base exclusions out from under the guard.
_HOME = os.path.expanduser("~")
_ENVIRON = {
    name: value
    for name in (
        "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)",
        "ProgramW6432", "OneDrive", "OneDriveConsumer", "OneDriveCommercial", "USERPROFILE",
        "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR",
        "XDG_CONFIG_DIRS", "XDG_DATA_DIRS",
        "XDG_DOCUMENTS_DIR", "XDG_DESKTOP_DIR", "XDG_DOWNLOAD_DIR", "PATHEXT", "TEMP", "TMP",
    )
    if (value := os.environ.get(name))
}
_TEMP = tempfile.gettempdir()

# HFS+ / Unicode ignorable format characters stripped during conservative name folding (design §3 S2).
_IGNORABLE_CHARS = frozenset(
    "\u00ad\u180e\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
    "\u2060\u2061\u2062\u2063\u2064\u2066\u2067\u2068\u2069\u206a\u206b\u206c\u206d\u206e\u206f\ufeff"
)
_GIT_SHORT_RE = re.compile(r"^git~\d+$")

# Fixed Git hook names from githooks(5) (design §3 S4).
GIT_HOOK_NAMES = frozenset({
    "applypatch-msg", "pre-applypatch", "post-applypatch",
    "pre-commit", "pre-merge-commit", "prepare-commit-msg", "commit-msg", "post-commit",
    "pre-rebase", "post-checkout", "post-merge", "pre-push",
    "pre-receive", "update", "proc-receive", "post-receive", "post-update",
    "reference-transaction", "push-to-checkout", "pre-auto-gc", "post-rewrite",
    "sendemail-validate", "fsmonitor-watchman",
    "p4-changelist", "p4-prepare-changelist", "p4-post-changelist", "p4-pre-submit",
    "post-index-change",
})

# Executable, script, loader, environment and Office-macro suffixes refused inside every root (design §2a R3/R4).
CODE_SUFFIXES = frozenset({
    # PATHEXT defaults & Windows launchers
    ".com", ".exe", ".bat", ".cmd", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msc",
    ".msi", ".scr", ".hta", ".reg", ".inf", ".lnk", ".url", ".pif",
    # Native shared libraries & Java
    ".dll", ".so", ".dylib", ".pyd", ".jar",
    # Shells, editors, scripting & DCC / engine code
    ".ps1", ".psm1", ".psd1", ".py", ".pyw", ".pth", ".pyc",
    ".sh", ".bash", ".zsh", ".csh", ".tcsh", ".ksh", ".fish", ".command",
    ".nu", ".xsh", ".elv", ".el", ".elc", ".vim",
    ".lua", ".mel", ".jsx", ".mjs", ".cjs", ".cs", ".gd",
    ".desktop", ".env", ".plist", ".scpt", ".applescript", ".app",
    # Office macro-enabled formats
    ".docm", ".dotm", ".xlsm", ".xltm", ".xlam", ".pptm", ".potm", ".ppam", ".ppsm", ".sldm",
})
# macOS executable/plug-in bundle suffixes: blocked at any directory depth inside a root.
_BUNDLE_SUFFIXES = frozenset({
    ".app", ".bundle", ".kext", ".plugin", ".prefpane", ".saver",
    ".qlgenerator", ".mdimporter", ".action", ".workflow", ".scptd",
})

_BROAD_USER_FOLDERS = ("Documents", "Desktop", "Downloads")
_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def _platform(platform=None):
    return platform or sys.platform


def _home(home=None):
    return str(home) if home is not None else _HOME


def _environ(environ=None):
    return _ENVIRON if environ is None else environ


def _pathmod(platform):
    return ntpath if platform == "win32" else posixpath


def _sep(platform):
    return "\\" if platform == "win32" else "/"


def fold_name(name, *, strip_trailing=True):
    """Maximal conservative fold for held-name comparisons (design §3 S2)."""
    if not isinstance(name, str):
        return ""
    cleaned = "".join(ch for ch in unicodedata.normalize("NFC", name) if ch not in _IGNORABLE_CHARS)
    folded = cleaned.casefold()
    if strip_trailing:
        folded = folded.rstrip(". ")
    return folded


def is_hidden_name(name):
    """True when a path component is a leading-dot hidden name after conservative folding."""
    if not isinstance(name, str) or name in ("", ".", ".."):
        return False
    folded = fold_name(name, strip_trailing=False)
    if folded in ("", ".", ".."):
        return False
    return folded.startswith(".")


def is_git_entry(name):
    """True when a path component is ``.git`` (including 8.3 alias) or a Git hook name."""
    folded = fold_name(name, strip_trailing=True)
    if not folded:
        return False
    if folded == ".git" or _GIT_SHORT_RE.match(folded):
        return True
    return folded in GIT_HOOK_NAMES


def pathext_suffixes(environ=None):
    """Normalized ``PATHEXT`` suffixes from ``environ`` (or startup environment)."""
    raw = _environ(environ).get("PATHEXT", "")
    if not raw:
        return ()
    out = []
    for item in raw.split(";"):
        part = fold_name(item.strip(), strip_trailing=True)
        if part and part.startswith(".") and part not in out:
            out.append(part)
    return tuple(out)


def is_code_suffix(name, *, pathext=()):
    """True when ``name`` ends with an executable, script, loader, environment or macro suffix."""
    if not isinstance(name, str) or not name:
        return False
    # Strip Windows Alternate Data Stream suffix (``file.py:stream`` -> ``file.py``).
    base = name.split(":", 1)[0]
    folded = fold_name(base, strip_trailing=True)
    if not folded or folded in (".", ".."):
        return False
    dot = folded.rfind(".")
    if dot < 0:
        return False
    suffix = folded[dot:]
    if suffix in CODE_SUFFIXES or suffix in pathext:
        return True
    return False


def _strip_win_verbatim(text):
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def _windows_hidden_attr(path):
    """True on Windows when ``path`` carries HIDDEN (0x2) or SYSTEM (0x4) attributes."""
    if sys.platform != "win32":
        return False
    try:
        info = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(info, "st_file_attributes", 0)
    return bool(attrs & (0x2 | 0x4))


def _ancestors_below_volume(path, platform):
    """Yield ``(ancestor_path, name)`` for every component strictly below the volume/FS root."""
    text = str(path)
    if platform == "win32":
        clean = _strip_win_verbatim(ntpath.normpath(text).replace("/", "\\"))
        drive, rest = ntpath.splitdrive(clean)
        cur = drive.rstrip("\\")
        for part in (p for p in rest.split("\\") if p):
            cur = (cur + "\\" + part) if cur else ("\\" + part)
            yield cur, part
        return
    clean = posixpath.normpath(text)
    cur = ""
    for part in (p for p in clean.split("/") if p):
        cur = cur + "/" + part
        yield cur, part


def _single_has_hidden_ancestor(candidate, plat, check_attr):
    if has_raw_hidden_component(candidate, plat):
        return True
    for ancestor, part in _ancestors_below_volume(candidate, plat):
        if is_hidden_name(part) or (plat == "win32" and check_attr(ancestor)):
            return True
    return False


def has_hidden_ancestor(path, *, platform=None, hidden_attr_fn=None, already_real=False):
    """True when ``path`` (spelled, intermediate symlink hops, or resolved) has a hidden ancestor below volume root."""
    plat = _platform(platform)
    check_attr = hidden_attr_fn if hidden_attr_fn is not None else _windows_hidden_attr
    candidates = (str(path),) if already_real else path_spellings(path, plat)
    return any(_single_has_hidden_ancestor(cand, plat, check_attr) for cand in candidates)


def _norm_key(path, platform):
    text = str(path)
    if platform == "win32":
        text = ntpath.normpath(text).replace("/", "\\")
        if text.startswith("\\\\?\\UNC\\"):
            text = "\\\\" + text[8:]
        elif text.startswith("\\\\?\\"):
            text = text[4:]
        text = text.rstrip("\\") if len(text) > 3 else text
        return unicodedata.normalize("NFC", text).casefold()
    text = posixpath.normpath(text)
    if len(text) > 1:
        text = text.rstrip("/")
    return unicodedata.normalize("NFC", text).casefold() if platform == "darwin" else text


def _within_key(path_key, root_key, platform):
    sep = _sep(platform)
    if path_key == root_key:
        return True
    prefix = root_key if root_key.endswith(sep) else root_key + sep
    return path_key.startswith(prefix)


def _strictly_within_key(path_key, root_key, platform):
    return len(path_key) > len(root_key) and _within_key(path_key, root_key, platform)


def _deepest_key(path_key, roots, platform):
    return max((len(root) for root in roots if _within_key(path_key, root, platform)), default=-1)


def _real_path(path, platform):
    text = str(path)
    if platform == sys.platform:
        try:
            return os.path.realpath(text)
        except (OSError, ValueError):
            return text
    return _pathmod(platform).normpath(text)


def _cached_real(path, platform, cache=None):
    text = str(path)
    if cache is None:
        return _real_path(text, platform)
    return cache.setdefault(text, _real_path(text, platform)) if text not in cache else cache[text]


def _both_keys(paths, platform, real_cache=None):
    out, seen = [], set()
    for raw in paths:
        if not raw:
            continue
        for variant in (raw, _cached_real(raw, platform, real_cache)):
            key = _norm_key(variant, platform)
            if key not in seen:
                seen.add(key)
                out.append(key)
    return out


def _config_and_exempt_bases(home_spelled, home_real, environ, platform, temp_dirs, real_cache=None):
    """Return ``(config_keys, exempt_keys, strict_exempt_keys)`` aligned 1:1 with ``write_bases.cc``."""
    pm = _pathmod(platform)
    bases, exempt, strict_exempt = [], [], []
    homes = (home_real,) if _norm_key(home_spelled, platform) == _norm_key(home_real, platform) else (home_spelled, home_real)
    if platform == "darwin":
        for h in homes:
            library = pm.join(h, "Library")
            library_real = _cached_real(library, platform, real_cache)
            bases.extend([library, pm.join(h, "Applications")])
            # Canonical, unredirected macOS synced project containers stay usable; redirected symlinks stay excluded.
            for container in ("Mobile Documents", "CloudStorage"):
                candidate = pm.join(library, container)
                expected = pm.join(library_real, container)
                resolved = _cached_real(candidate, platform, real_cache)
                if _norm_key(resolved, platform) == _norm_key(expected, platform):
                    strict_exempt.extend((candidate, resolved))
        bases.extend(["/Library", "/Applications", "/System", "/etc", "/private/etc"])
    elif platform == "win32":
        bases.extend(pm.join(h, "AppData") for h in homes)
        for var in ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "SystemRoot",
                    "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            value = environ.get(var)
            if value and pm.isabs(value):
                bases.append(value)
    else:
        for var, default in (
            ("XDG_CONFIG_HOME", ".config"),
            ("XDG_DATA_HOME", ".local/share"),
            ("XDG_STATE_HOME", ".local/state"),
            ("XDG_CACHE_HOME", ".cache"),
        ):
            value = environ.get(var)
            if value and pm.isabs(value):
                bases.append(value)
            else:
                bases.extend(pm.join(h, default) for h in homes)
        runtime_dir = environ.get("XDG_RUNTIME_DIR")
        if runtime_dir and pm.isabs(runtime_dir):
            bases.append(runtime_dir)
        for var in ("XDG_CONFIG_DIRS", "XDG_DATA_DIRS"):
            for entry in (environ.get(var, "").split(":") if environ.get(var) else ()):
                if entry and pm.isabs(entry):
                    bases.append(entry)
        bases.append("/etc")
    base_keys = _both_keys(bases, platform, real_cache)
    exempt_keys = _both_keys(exempt, platform, real_cache)
    strict_exempt_keys = _both_keys(strict_exempt, platform, real_cache)
    temps = list(temp_dirs) if temp_dirs else ([_TEMP] if platform == sys.platform else [])
    if platform == "win32":
        for var in ("TEMP", "TMP"):
            val = environ.get(var)
            if val and pm.isabs(val):
                temps.append(val)
    for tmp in temps:
        if not tmp or not pm.isabs(str(tmp)):
            continue
        for tk in _both_keys((tmp,), platform, real_cache):
            if any(_within_key(tk, bk, platform) for bk in base_keys) and tk not in exempt_keys:
                exempt_keys.append(tk)
    return base_keys, exempt_keys, strict_exempt_keys


def _broad_user_bases(home_spelled, home_real, environ, platform, *, include_win_known=False, real_cache=None):
    """OS user folders (Documents, Desktop, Downloads and common redirections)."""
    pm = _pathmod(platform)
    homes = (home_real,) if _norm_key(home_spelled, platform) == _norm_key(home_real, platform) else (home_spelled, home_real)
    found = [pm.join(h, name) for h in homes for name in _BROAD_USER_FOLDERS]
    if platform == "darwin":
        library = pm.join(home_real, "Library")
        library_real = _cached_real(library, platform, real_cache)
        mobile_docs = pm.join(library, "Mobile Documents")
        if _norm_key(_cached_real(mobile_docs, platform, real_cache), platform) == _norm_key(
                pm.join(library_real, "Mobile Documents"), platform):
            icloud_drive = pm.join(mobile_docs, "com~apple~CloudDocs")
            found.append(icloud_drive)
            found.extend(pm.join(icloud_drive, name) for name in _BROAD_USER_FOLDERS)
    elif platform == "win32":
        if include_win_known:
            found.extend(_WIN_KNOWN_FOLDERS)
        for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            base = environ.get(var)
            if base and pm.isabs(base):
                found.extend(pm.join(base, name) for name in _BROAD_USER_FOLDERS)
    else:
        for var in ("XDG_DOCUMENTS_DIR", "XDG_DESKTOP_DIR", "XDG_DOWNLOAD_DIR"):
            value = environ.get(var)
            if value and pm.isabs(value):
                found.append(value)
        cfg = environ.get("XDG_CONFIG_HOME")
        cfg_dir = cfg if cfg and pm.isabs(cfg) else pm.join(home_real, ".config")
        found.extend(_read_xdg_user_dirs(cfg_dir, home_real))
    return _both_keys(found, platform, real_cache)


def _is_fs_root(path_key, platform):
    if platform == "win32":
        drive, rest = ntpath.splitdrive(path_key)
        return bool(drive) and rest in ("", "\\")
    return path_key == "/"


class PolicyContext:
    """Call-local precomputed base keys for a single live scan or publish (never cached across calls)."""

    __slots__ = ("plat", "env", "home_spelled", "home_real", "hk", "include_win_known",
                 "config_keys", "exempt_keys", "strict_exempt_keys", "_broad_keys", "_real_cache")

    def __init__(self, *, home=None, environ=None, platform=None, temp_dirs=()):
        self.plat, self.env, self._real_cache = _platform(platform), _environ(environ), {}
        self.home_spelled = _home(home)
        self.home_real = _cached_real(self.home_spelled, self.plat, self._real_cache)
        self.hk = _norm_key(self.home_real, self.plat)
        self.include_win_known = (home is None and environ is None)
        self.config_keys, self.exempt_keys, self.strict_exempt_keys = _config_and_exempt_bases(
            self.home_spelled, self.home_real, self.env, self.plat, temp_dirs, self._real_cache)
        self._broad_keys = None

    def broad_keys(self):
        if self._broad_keys is None:
            self._broad_keys = _broad_user_bases(
                self.home_spelled, self.home_real, self.env, self.plat,
                include_win_known=self.include_win_known, real_cache=self._real_cache)
        return self._broad_keys


def make_policy_context(*, home=None, environ=None, platform=None, temp_dirs=()):
    return PolicyContext(home=home, environ=environ, platform=platform, temp_dirs=temp_dirs)


def _hidden_or_config(path, ctx, hidden_attr_fn=None, already_real=False):
    check_attr = hidden_attr_fn if hidden_attr_fn is not None else _windows_hidden_attr
    candidates = (str(path),) if already_real else path_spellings(path, ctx.plat)
    for cand in candidates:
        if _single_has_hidden_ancestor(cand, ctx.plat, check_attr):
            return "hidden"
    for cand in candidates:
        ck = _norm_key(cand, ctx.plat)
        deepest_exempt = max(
            _deepest_key(ck, ctx.exempt_keys, ctx.plat),
            max((len(root) for root in ctx.strict_exempt_keys if _strictly_within_key(ck, root, ctx.plat)), default=-1),
        )
        if _deepest_key(ck, ctx.config_keys, ctx.plat) > deepest_exempt:
            return "config"
    return None


def base_classification(path, *, home=None, environ=None, platform=None, temp_dirs=(), hidden_attr_fn=None,
                        ctx=None, already_real=False):
    """Classify ``path`` under R1/MUST-1/MUST-4 base policy: ``"hidden"``, ``"config"``, ``"broad"``, or ``"normal"``."""
    pctx = ctx if ctx is not None else PolicyContext(
        home=home, environ=environ, platform=platform, temp_dirs=temp_dirs)
    found = _hidden_or_config(path, pctx, hidden_attr_fn, already_real=already_real)
    if found is not None:
        return found
    real = str(path) if already_real else _real_path(path, pctx.plat)
    pk = _norm_key(real, pctx.plat)
    if _is_fs_root(pk, pctx.plat) or pk == pctx.hk or _within_key(pctx.hk, pk, pctx.plat):
        return "broad"
    if (any(_within_key(bk, pk, pctx.plat) for bk in pctx.broad_keys())
            or any(_within_key(ck, pk, pctx.plat) for ck in pctx.config_keys)):
        return "broad"
    return "normal"


def is_hidden_or_config_base(path, *, home=None, environ=None, platform=None, temp_dirs=(), hidden_attr_fn=None,
                              ctx=None, already_real=False):
    """Fast hidden/config check (skips broad OS user-folder probes)."""
    pctx = ctx if ctx is not None else PolicyContext(
        home=home, environ=environ, platform=platform, temp_dirs=temp_dirs)
    return _hidden_or_config(path, pctx, hidden_attr_fn, already_real=already_real) is not None


def is_broad_base(path, *, home=None, environ=None, platform=None, temp_dirs=(), hidden_attr_fn=None,
                  ctx=None, already_real=False):
    return base_classification(path, home=home, environ=environ, platform=platform, temp_dirs=temp_dirs,
                               hidden_attr_fn=hidden_attr_fn, ctx=ctx, already_real=already_real) == "broad"


def stat_dir_identity(path):
    """Return ``(st_dev, st_ino)`` if ``path`` exists as a directory, else ``None``."""
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return None
    return (info.st_dev, info.st_ino) if stat.S_ISDIR(info.st_mode) else None


def nearest_existing_dir(path, *, platform=None):
    """The folder itself if it exists as a dir, its parent if an existing file, else nearest existing parent dir."""
    plat = _platform(platform)
    pm = _pathmod(plat)
    current = pm.normpath(str(path))
    while True:
        try:
            info = os.stat(current)
            if stat.S_ISDIR(info.st_mode):
                return current
        except (OSError, ValueError):
            pass
        parent = pm.dirname(current)
        if not parent or parent == current:
            return None
        current = parent


from .write_roots_inner import (  # noqa: E402, F401
    capture_windows_known_folders,
    has_raw_hidden_component,
    inner_rule_refusal,
    is_removable_hidden,
    path_spellings,
    raw_path_refusal,
    read_xdg_user_dirs as _read_xdg_user_dirs,
)
_WIN_KNOWN_FOLDERS = capture_windows_known_folders()
