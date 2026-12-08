# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Import each Python extension module a package bundles, alone, in a fresh isolated process of the package's own
Python, with no environment from the launcher: ``python_import_each.py TOP [--package-only]``. TOP holds the
version folder (``<version>/python``): the Linux package's top folder, or ``Angelo.app/Contents/Resources``.

A module that needs a library beside it must find it through its own search path, never because an earlier import
happened to load it (MaterialX's renderers needed ``PyMaterialXGenShader`` that way, 2.2.0, on Linux and macOS).
Strict (the clean distributions of ``linux_ldd_containers.sh``, which have a graphical session's libraries, and the
macOS release build): every load error fails.
``--package-only`` (``linux_package_checks.py`` on a build machine, which lacks a desktop's ``libOpenGL.so.0``): a system
library the package does not ship is left to the strict run. Standard library only; run by the package's Python.
"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# What a failed import says when a library did not load, rather than a module Python could not find: the Linux
# loader's words, then dyld's.
LOAD_ERRORS = ("cannot open shared object file", "undefined symbol", "wrong ELF class", "version `GLIBC",
               "cannot load", "file too short", "Library not loaded", "Symbol not found", "incompatible architecture",
               "code signature")
ABSENT = re.compile(r"([^\s:]+\.so[.\d]*): cannot open shared object file")


def extension_modules(top):
    """(module name, path) of every Python extension module the package bundles in its site-packages."""
    for site in sorted(Path(top).glob("*/python/lib/python3*/site-packages")):
        for path in sorted(site.rglob("*.so")):
            if path.is_symlink() or "tests" in path.relative_to(site).parts:
                continue
            parts = list(path.relative_to(site).parts)
            parts[-1] = parts[-1].split(".")[0]
            if all(part.isidentifier() for part in parts):
                yield ".".join(parts), path


def package_python(top):
    """The package's own Python (``<version>/python/bin/python3.<minor>``), or None."""
    found = sorted(path for path in Path(top).glob("*/python/bin/python3.*") if path.name[len("python3."):].isdigit())
    return found[0] if found else None


def problems(top, strict=True, timeout=120):
    """Each module that does not import alone, with why; ``strict`` False leaves a system library out (see above)."""
    python = package_python(top)
    if python is None:
        return ["the package has no Python of its own to import its extension modules with"]
    shipped = {path.name for path in Path(top).rglob("*.so*")}
    found = []
    with tempfile.TemporaryDirectory(prefix="angelo-linux-imports-") as home:
        for module, path in extension_modules(top):
            try:
                done = subprocess.run([str(python), "-I", "-c", "import importlib, sys\n"
                                       "importlib.import_module(sys.argv[1])", module],
                                      env={"PATH": "/usr/bin:/bin", "HOME": home, "TMPDIR": home},
                                      capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                found.append("%s did not finish importing in %d s" % (module, timeout))
                continue
            if not done.returncode or not any(marker in done.stderr for marker in LOAD_ERRORS):
                continue
            last = next((line for line in reversed(done.stderr.splitlines()) if line.strip()), "").strip()
            absent = ABSENT.search(last)
            if not strict and absent and absent.group(1) not in shipped:
                continue   # the system's, not the package's: judged where a desktop's libraries are
            found.append("%s (%s) does not import alone: %s" % (module, path.name, last))
    return found


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0].startswith("-"):
        print("usage: python_import_each.py TOP [--package-only]", file=sys.stderr)
        return 2
    top = Path(argv[0])
    found = problems(top, strict="--package-only" not in argv)
    for line in found:
        print("IMPORT FAILED %s" % line)
    print("imported alone: %d extension modules, %d failed" % (len(list(extension_modules(top))), len(found)))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
