# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The C++ compiler host tests compile with: one that compiles its own standard library on this machine.

A compiler and the standard library headers it picks up must match. On Windows clang uses the newest Visual Studio's
MSVC STL, and that STL refuses an older clang outright (2026-11-25, GitHub's windows-latest: Visual Studio 18, MSVC
14.52.37025, with LLVM clang 20 on PATH: "error STL1000: Unexpected compiler version, expected Clang 22 or newer"), so
both compile tests failed on every Angelo source line. Candidates, in order: ``CXX``; on Windows each Visual Studio's
own clang (``VC\\Tools\\Llvm``, which uses its own installation's MSVC, newest first); clang++, g++ and c++ on PATH.
Each is probed once per process on standard headers alone, and the first that compiles them is used. When candidates
exist but none compiles its own standard library, a test skips as an environment problem naming each compiler and its
first error: that is the machine's toolchain, never Angelo's code (``mismatch_reason``).
"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

PROBE = "#include <cstdint>\n#include <cstdlib>\n#include <cstring>\n#include <string>\n#include <vector>\n"
_FOUND = {}


def _visual_studio_clangs():
    """Each Visual Studio installation's bundled clang++, newest installation first (Windows only)."""
    if os.name != "nt":
        return []
    vswhere = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                   "Microsoft Visual Studio", "Installer", "vswhere.exe")
    if not vswhere.is_file():
        return []
    try:
        listed = subprocess.run([str(vswhere), "-all", "-prerelease", "-products", "*", "-sort", "-property",
                                 "installationPath"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for root in filter(None, (line.strip() for line in listed.splitlines())):
        for name in ("clang++.exe", "clang.exe"):
            path = Path(root, "VC", "Tools", "Llvm", "x64", "bin", name)
            if path.is_file():
                found.append(str(path))
                break
    return found


def candidates():
    """Every compiler worth probing, in order of preference, each once."""
    named = [os.environ["CXX"]] if os.environ.get("CXX") else []
    on_path = [shutil.which(name) for name in (*named, "clang++", "g++", "c++")]
    seen, ordered = set(), []
    for path in [shutil.which(named[0]) if named else None, *_visual_studio_clangs(), *on_path]:
        key = os.path.normcase(os.path.realpath(path)) if path else None
        if key and key not in seen:
            seen.add(key)
            ordered.append(path)
    return ordered


def command(path):
    """The driver invocation for ``path``: Visual Studio ships clang.exe where clang++.exe may be missing."""
    return [path, "--driver-mode=g++"] if Path(path).name.lower() == "clang.exe" else [path]


def _probe(path):
    """None when ``path`` compiles the standard headers, else its first error line."""
    with tempfile.TemporaryDirectory(prefix="angelo-cxx-probe-") as directory:
        source = Path(directory, "probe.cc")
        source.write_text(PROBE, encoding="utf-8")
        try:
            result = subprocess.run(command(path) + ["-std=c++17", "-fsyntax-only", str(source)],
                                    capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as error:
            return "%s: %s" % (type(error).__name__, error)
    if result.returncode == 0:
        return None
    lines = (result.stderr or result.stdout).splitlines()
    return next((line.strip() for line in lines if "error" in line.lower()), lines[0].strip() if lines else
                "exit %d" % result.returncode)


def find():
    """``(compiler command or None, {path: first error})``: the first candidate that compiles its own standard
    library, and why each one before it did not. Probed once per process."""
    if "result" not in _FOUND:
        failures, chosen = {}, None
        for path in candidates():
            error = _probe(path)
            if error is None:
                chosen = command(path)
                break
            failures[path] = error
        _FOUND["result"] = (chosen, failures)
    return _FOUND["result"]


def mismatch_reason(failures):
    """The environment skip's words when compilers exist but none compiles its own standard library."""
    return ("no C++ compiler on this machine compiles its own standard library headers, so this is the machine's "
            "toolchain, not Angelo's code (a compiler older than the standard library it finds, such as an LLVM clang "
            "older than Visual Studio's MSVC STL accepts; use the clang that ships with that Visual Studio, or set "
            "CXX): " + "; ".join("%s: %s" % (path, error) for path, error in failures.items()))
