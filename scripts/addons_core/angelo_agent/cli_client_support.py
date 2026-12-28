# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Discovery and argv extraction helpers for the bundled ``angelo-lite`` CLI binary.

Split out of ``cli_client.py`` to keep both modules compact while preserving
pure-stdlib execution (no ``bpy`` or third-party imports).
"""

import os
import re
import shutil
import sys
from pathlib import Path

from . import agent_runtime
from .blender_release import RELEASE

_VERSION_DIR_RE = re.compile(r"^\d+\.\d+$")
_GLOBAL_VALUE_FLAGS = frozenset({"--client", "--format", "--state-dir", "--file", "--output"})
_GLOBAL_BOOL_FLAGS = frozenset({"--in-place", "--daemon", "--no-daemon"})


def _bounded_lite_candidates(platform, exe_name, executable, module):
    """Return ``(candidates, roots)`` for ``angelo-lite`` in known install/bundle layouts only.

    Never walks arbitrary ancestor directories up to ``/``, so a stray or hostile binary
    dropped in an ancestor folder (e.g. ``/tmp/angelo-lite`` or ``$HOME/angelo-lite``) is
    never probed or executed.
    """
    candidates = []
    roots = []
    seen_candidates = set()
    seen_roots = set()

    def add_candidate(path):
        key = str(path)
        if key not in seen_candidates:
            seen_candidates.add(key)
            candidates.append(path)

    def add_root(path):
        key = str(path)
        if key not in seen_roots:
            seen_roots.add(key)
            roots.append(path)

    # 1. Relative to this module's install place (unresolved first so symlinked dev add-ons
    # keep pointing at their host app, matching agent_runtime.install_root).
    mod_paths = [Path(module)]
    try:
        resolved_mod = mod_paths[0].resolve()
        if resolved_mod != mod_paths[0]:
            mod_paths.append(resolved_mod)
    except OSError:
        pass
    for mod_path in mod_paths:
        parents = mod_path.parents
        if len(parents) > 3 and parents[2].name == "scripts":
            ver_dir = parents[3]
            looks_like_install = (
                ver_dir.name == RELEASE
                or bool(_VERSION_DIR_RE.match(ver_dir.name))
                or (ver_dir / "python").is_dir()
            )
            if platform == "darwin":
                if len(parents) > 6 and parents[4].name == "Resources" and parents[5].name == "Contents":
                    app_root = parents[6]
                    add_root(app_root)
                    add_candidate(app_root / "Contents" / "MacOS" / exe_name)
            elif looks_like_install:
                if len(parents) > 4:
                    install_root = parents[4]
                    add_root(install_root)
                    add_candidate(install_root / exe_name)
                # Non-portable Unix install: <prefix>/share/{blender,angelo}/<ver>/scripts/...
                if (
                    platform != "win32"
                    and len(parents) > 6
                    and parents[5].name == "share"
                ):
                    prefix = parents[6]
                    add_root(prefix)
                    add_candidate(prefix / "bin" / exe_name)

    # 2. Relative to the bundled Python interpreter (e.g. Angelo.app/Contents/Resources/<ver>/python/bin/python3.13
    # or <install>/<ver>/python/bin/python[.exe]).
    if executable:
        py_paths = [Path(executable)]
        try:
            resolved_py = py_paths[0].resolve()
            if resolved_py != py_paths[0]:
                py_paths.append(resolved_py)
        except OSError:
            pass
        for py_path in py_paths:
            parents = py_path.parents
            if platform == "darwin":
                if len(parents) > 5 and parents[4].name == "Contents" and parents[3].name == "Resources":
                    app_root = parents[5]
                    add_root(app_root)
                    add_candidate(app_root / "Contents" / "MacOS" / exe_name)
            if len(parents) > 3 and parents[0].name == "bin" and parents[1].name == "python":
                ver_dir = parents[2]
                if ver_dir.name == RELEASE or bool(_VERSION_DIR_RE.match(ver_dir.name)):
                    install_root = parents[3]
                    add_root(install_root)
                    add_candidate(install_root / exe_name)
                    if platform != "win32" and len(parents) > 5 and parents[4].name == "share":
                        prefix = parents[5]
                        add_root(prefix)
                        add_candidate(prefix / "bin" / exe_name)

    return candidates, roots


def _is_release_install(platform, roots, module):
    """True when running from a sealed release build carrying the pinned release_marker."""
    if agent_runtime.release_build(platform=platform, binary="", module=str(module)):
        return True
    files = agent_runtime.layout(platform)
    marker = files.get("release_marker") if files else None
    if not marker:
        return False
    return any((root / marker).is_file() for root in roots)


def find_angelo_lite(environ=None, *, platform=None, executable=None, module=None):
    """Locate the bundled standalone ``angelo-lite`` native binary without booting Blender.

    In a release build (identified by the pinned ``release_marker``, matching ``agent_runtime``),
    ``ANGELO_LITE_BIN`` and ``PATH`` lookups are refused so only the signed bundled binary runs.
    """
    env = os.environ if environ is None else environ
    plat = sys.platform if platform is None else platform
    exe = sys.executable if executable is None else executable
    mod = __file__ if module is None else module
    exe_name = "angelo-lite.exe" if plat == "win32" else "angelo-lite"

    candidates, roots = _bounded_lite_candidates(plat, exe_name, exe, mod)
    is_release = _is_release_install(plat, roots, mod)

    if not is_release:
        override = env.get("ANGELO_LITE_BIN")
        if override:
            p = Path(override)
            if p.is_file() and os.access(p, os.X_OK):
                return p
        # Dev build-tree fallback: <build>/bin/angelo-lite beside <build>/bin/Angelo.app
        for root in roots:
            if plat == "darwin" and root.parent.name == "bin":
                candidates.append(root.parent / exe_name)

    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand

    if is_release:
        return None

    found = shutil.which(exe_name, path=env.get("PATH"))
    return Path(found) if found else None


def _extract_subcommand_invocation(raw_argv, subcommand):
    """If ``raw_argv`` invokes ``subcommand`` (even after leading global flags such as
    ``--format text`` or ``--client foo``), return ``(sub_args, output_format)``; else ``None``."""
    output_format = "json"
    i = 0
    while i < len(raw_argv):
        token = raw_argv[i]
        if token == "--":
            return None
        if token in _GLOBAL_BOOL_FLAGS:
            i += 1
            continue
        if token in _GLOBAL_VALUE_FLAGS:
            if i + 1 >= len(raw_argv):
                return None
            if token == "--format":
                if raw_argv[i + 1] not in ("json", "text"):
                    return None
                output_format = raw_argv[i + 1]
            i += 2
            continue
        if token.startswith("--") and "=" in token:
            flag, value = token.split("=", 1)
            if flag in _GLOBAL_VALUE_FLAGS:
                if flag == "--format":
                    if value not in ("json", "text"):
                        return None
                    output_format = value
                i += 1
                continue
        if token.startswith("-"):
            return None
        if token == subcommand:
            return raw_argv[i + 1:], output_format
        return None
    return None


def _extract_lite_invocation(raw_argv):
    """If ``raw_argv`` invokes the ``lite`` subcommand (even after leading global flags), return ``(lite_args, output_format)``."""
    return _extract_subcommand_invocation(raw_argv, "lite")


def _extract_convert_invocation(raw_argv):
    """If ``raw_argv`` invokes the ``convert`` subcommand (even with leading options after ``convert``), return ``(convert_args, output_format)``."""
    return _extract_subcommand_invocation(raw_argv, "convert")
