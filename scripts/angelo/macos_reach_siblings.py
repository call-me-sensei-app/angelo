#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Give every Mach-O file in an app bundle that loads a library beside it through ``@rpath`` an ``@loader_path``
search path: ``macos_reach_siblings.py APP``. The macOS release build runs it after the install, before any signature
but the linker's (``build_release_macos.sh``); the release signer then signs what it changed.

Blender's precompiled Python extensions search only the bundle's ``lib`` folder (``harvest_rpath_python`` in
``build_files/build_environment/cmake/harvest.cmake``: one ``LC_RPATH`` of ``@loader_path/<relative>../lib``). MaterialX's
renderers load ``@rpath/PyMaterialXGenShader...`` from their own folder, so a plain ``import MaterialX.PyMaterialXRender``
failed unless that sibling had been imported first (2.2.0; stock Blender 5.2 is the same, and Linux had the same gap).
Which files need it is read from each file's own load commands (``macho.read``, what ``otool -L`` lists), never from a
list of names. ``install_name_tool`` invalidates the linker's ad-hoc signature, which arm64 refuses to load, so each
changed file is signed ad hoc again at once; the release signer replaces that with the Developer ID signature.

Standard library plus the Xcode command-line tools (``install_name_tool``, ``codesign``). No bpy.
"""

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import macho  # noqa: E402  (beside this file)

LOADER = "@loader_path"


def _search_folders(path, rpaths):
    """The folders ``@rpath`` stands for in ``path``: its ``@loader_path`` entries, resolved."""
    folders = []
    for entry in rpaths:
        if entry == LOADER or entry.startswith(LOADER + "/"):
            folders.append(Path(os.path.normpath(str(path.parent) + entry[len(LOADER):])))
    return folders


def unreached_siblings(path, info):
    """The ``@rpath`` libraries ``path`` loads that sit in its own folder and that none of its search paths reach."""
    folders = _search_folders(path, info.rpaths)
    names = [name[len("@rpath/"):] for name in info.dylibs if name.startswith("@rpath/")]
    return [name for name in names if "/" not in name and (path.parent / name).exists()
            and not any((folder / name).exists() for folder in folders)]


def reach_siblings(bundle, runner=subprocess.run):
    """Add ``@loader_path`` to every Mach-O file under ``bundle`` with an unreached sibling (see above), sign each
    changed file ad hoc again, and return the changed files (relative paths)."""
    bundle = Path(bundle)
    changed = []
    for folder, _dirs, files in os.walk(bundle):
        for name in sorted(files):
            path = Path(folder) / name
            if path.is_symlink():
                continue
            try:
                info = macho.read(path)
            except (OSError, ValueError):
                continue
            if info is None or not unreached_siblings(path, info):
                continue
            mode = path.stat().st_mode
            path.chmod(mode | 0o200)
            try:
                runner(["install_name_tool", "-add_rpath", LOADER, str(path)], check=True, capture_output=True)
                runner(["codesign", "--force", "--sign", "-", str(path)], check=True, capture_output=True)
            finally:
                path.chmod(mode)
            changed.append(path.relative_to(bundle).as_posix())
    return changed


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if len(argv) != 1:
        print("usage: macos_reach_siblings.py APP", file=sys.stderr)
        return 2
    try:
        changed = reach_siblings(argv[0])
    except subprocess.CalledProcessError as error:
        print("macos_reach_siblings: %s failed: %s" % (error.cmd[0], (error.stderr or b"").decode(errors="replace")),
              file=sys.stderr)
        return 1
    print("gave @loader_path to %d file(s) loading a library beside them%s"
          % (len(changed), "".join("\n  " + name for name in changed)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
