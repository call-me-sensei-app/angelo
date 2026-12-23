#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prune verified unused bundle payload, deduplicate assets, and strip Mach-O symbols in Angelo installs.

Usage:
  python3 scripts/angelo/prune_app_bundle.py <Angelo.app|install_dir> [--apply] [--skip-strip] [--skip-vtk] [--prune-locales]

What this script does (dry-run by default; pass ``--apply`` to modify the bundle):
  1. Exact transitive Mach-O dylib closure for ``OCP`` (OpenCASCADE 8.0) against ``vtkmodules``:
     resolves every non-system ``otool -L`` dependency recursively starting from ``OCP`` binaries.
     Fail-closed: if any non-system dependency is unresolved, ``vtkmodules`` is left untouched.
     Removes unreferenced ``vtkmodules`` files AND stale ``site-packages/vtk.py``.
  2. Prunes transitive wheel packages with zero runtime references in Angelo (``matplotlib``,
     ``mpl_toolkits``, ``fontTools``, ``Cython``, ``docutils``, ``contourpy``, ``kiwisolver``,
     ``cycler``, ``pyparsing``), parsing each package's ``.dist-info/RECORD`` first so console
     scripts in ``python/bin/`` (which carry build-time shebangs!) and ``.pth`` files are cleanly
     removed with zero builder-path leaks.
  3. Prunes verified Python runtime leftovers (``ensurepip/_bundled``, ``pydoc_data``, ``tzdata``
     on macOS, ``numpy/{f2py,testing,_core/include}``, Windows ``.exe`` launchers in wheels,
     duplicate stdlib ``.opt-1.pyc`` caches, and orphaned/wrong-version ``.pyc`` files).
  4. Deduplicates identical copies of MaterialX ``libraries/`` across ``Resources/lib/materialx``,
     ``Resources/lib/usd/usdMtlx/resources``, and ``site-packages/MaterialX`` via relative symlinks.
  5. Optional (``--prune-locales``): keeps only locales that ship ``angelo.mo`` (20 full Angelo
     locales, dropping 30 mixed-language ``blender.mo`` files, saving ~36.6 MiB).
  6. Strips local/debug symbols (``strip -S -x``, preserving all global/exported ABI symbols) from
     ``Contents/MacOS/Angelo``, ``python/bin/python3.*``, and ``Contents/Resources/**/*.{dylib,so}``,
     plus full ``strip`` on standalone ``Contents/Helpers/codex*`` executables, then refreshes
     ad-hoc signatures (``codesign --force --sign -``) so Apple Silicon AMFI/dyld always succeeds.

Standard library + macOS Xcode command-line tools (``otool``, ``strip``, ``codesign``). No bpy.
"""

from collections import deque
import argparse
import csv
import importlib.util
import lzma
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

UNUSED_PACKAGES = (
    "matplotlib",
    "mpl_toolkits",
    "fontTools",
    "Cython",
    "cython.py",
    "pyximport",
    "docutils",
    "contourpy",
    "kiwisolver",
    "cycler",
    "pyparsing",
    "pylab.py",
    "vtk.py",
    "setuptools",
    "pkg_resources",
    "_distutils_hack",
    "distutils-precedence.pth",
    "autopep8.py",
    "pycodestyle.py",
    "pyproject_metadata",
    "mesonbuild",
    "PIL",
)

UNIX_ONLY_UNUSED_PACKAGES = (
    "tzdata",
)

UNUSED_DIST_PREFIXES = (
    "matplotlib-",
    "fonttools-",
    "cython-",
    "docutils-",
    "contourpy-",
    "kiwisolver-",
    "cycler-",
    "pyparsing-",
    "vtk-",
    "setuptools-",
    "autopep8-",
    "pycodestyle-",
    "pyproject_metadata-",
    "meson-",
    "pillow-",
)

UNIX_ONLY_UNUSED_DIST_PREFIXES = (
    "tzdata-",
)

_PYC_TAG = re.compile(r"\.cpython-(\d+)(?:\.opt-\d+)?\.pyc$")
_WIN_PY_DLL = re.compile(r"^python(3\d+)(?:_d)?\.dll$", re.IGNORECASE)


def _fmt_mb(num_bytes):
    return f"{num_bytes / (1024 * 1024):.1f} MiB"


def _file_size(path):
    try:
        if path.is_symlink():
            return 0
        return path.stat().st_size
    except OSError:
        return 0


def _dir_size(path):
    if not path.exists() or path.is_symlink():
        return 0
    if path.is_file():
        return _file_size(path)
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            total += _file_size(Path(root) / name)
    return total


def _resources_root(app):
    """Return ``Contents/Resources`` for a macOS ``.app`` bundle, or ``app`` for a portable Linux/Windows install."""
    contents = app / "Contents"
    return (contents / "Resources") if contents.is_dir() else app


def _is_windows_install(app):
    """True when pruning a Windows install layout (on Windows or when inspecting a staged Windows tree)."""
    if (app / "Contents").is_dir():
        return False
    if sys.platform == "win32":
        return True
    return bool(
        any(app.glob("*.exe"))
        or any(app.glob("[0-9]*.[0-9]*/python/bin/python*.exe"))
        or any(app.glob("[0-9]*.[0-9]*/python/lib/site-packages"))
    )


def _detect_py_tag(app, py_root, py_lib):
    """Detect CPython tag digits (e.g. ``'313'``) across Unix (`python3.13/`) and Windows (`lib/` + `python313.dll`)."""
    m = re.search(r"python(\d+)\.(\d+)$", py_lib.name)
    if m:
        return f"{m.group(1)}{m.group(2)}"
    for search_dir in (py_root / "bin", app):
        if search_dir.is_dir():
            for entry in sorted(search_dir.iterdir()):
                dm = _WIN_PY_DLL.match(entry.name)
                if dm:
                    return dm.group(1)
    for pyc_root in (py_lib, py_root.parent / "scripts"):
        if pyc_root.is_dir():
            for pyc in pyc_root.rglob("*.pyc"):
                tm = _PYC_TAG.search(pyc.name)
                if tm:
                    return tm.group(1)
    return None


def _find_python_info(app):
    """Return (py_root, py_lib, site_packages_path, py_tag_digits) or Nones."""
    resources = _resources_root(app)
    for pattern in ("*/python/lib/python3.*/site-packages", "*/python/lib/site-packages"):
        for site in sorted(resources.glob(pattern)):
            py_lib = site.parent
            py_root = py_lib.parent if py_lib.name.lower() == "lib" else py_lib.parent.parent
            tag = _detect_py_tag(app, py_root, py_lib)
            return py_root, py_lib, site, tag
    return None, None, None, None


def _otool_deps(path):
    out = subprocess.check_output(["otool", "-L", str(path)], text=True)
    deps = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        deps.append(line.split(" (", 1)[0])
    return deps


def _prune_vtk_closure(site, apply):
    """Compute exact transitive Mach-O closure for OCP and prune unreferenced vtkmodules files."""
    ocp_dir = site / "OCP"
    vtk_dir = site / "vtkmodules"
    if not ocp_dir.is_dir() or not vtk_dir.is_dir():
        return 0, 0, "skipped (OCP or vtkmodules not present)", set()

    dylib_map = {}
    for base in (ocp_dir / ".dylibs", vtk_dir / ".dylibs", ocp_dir, vtk_dir):
        if base.exists():
            for p in base.rglob("*"):
                if p.is_file() or p.is_symlink():
                    dylib_map.setdefault(p.name, p)

    seeds = [
        p for p in ocp_dir.rglob("*")
        if p.is_file() and not p.is_symlink() and (p.suffix in (".so", ".dylib") or ".dylib" in p.name)
    ]
    if not seeds:
        return 0, 0, "skipped (no OCP Mach-O binaries found)", set()

    visited = set()
    queue = deque()
    for seed in seeds:
        resolved = seed.resolve()
        if resolved not in visited:
            visited.add(resolved)
            queue.append(resolved)

    vtk_keep = set()
    unresolved = []
    while queue:
        cur = queue.popleft()
        for dep in _otool_deps(cur):
            if dep.startswith(("/usr/lib/", "/System/", "@executable_path/")):
                continue
            name = Path(dep).name
            candidates = []
            if dep.startswith("@loader_path/"):
                candidates.append(cur.parent / dep[len("@loader_path/"):])
            elif dep.startswith("@rpath/"):
                rel = dep[len("@rpath/"):]
                candidates.extend([cur.parent / rel, ocp_dir / ".dylibs" / rel, vtk_dir / ".dylibs" / rel])
            if name in dylib_map:
                candidates.append(dylib_map[name])
            found = next((c for c in candidates if c.exists() or c.is_symlink()), None)
            if found is None:
                unresolved.append((cur.name, dep))
                continue
            for item in (found, found.resolve()):
                try:
                    item.relative_to(vtk_dir)
                except ValueError:
                    continue
                vtk_keep.add(item)
            resolved = found.resolve()
            if resolved.is_file() and resolved not in visited:
                visited.add(resolved)
                queue.append(resolved)

    if unresolved:
        return 0, 0, f"ABORTED fail-closed ({len(unresolved)} unresolved deps: {unresolved[:3]})", set()

    for p in vtk_dir.rglob("*"):
        if p.is_symlink():
            try:
                if p.resolve() in vtk_keep:
                    vtk_keep.add(p)
            except OSError:
                pass

    pruned_paths = set()
    pruned_files = 0
    saved_bytes = 0
    for p in sorted(vtk_dir.rglob("*"), reverse=True):
        if p.is_file() or p.is_symlink():
            if p not in vtk_keep:
                saved_bytes += _file_size(p)
                pruned_files += 1
                pruned_paths.add(p)
                if apply:
                    p.unlink(missing_ok=True)
        elif p.is_dir() and apply:
            try:
                p.rmdir()
            except OSError:
                pass

    return pruned_files, saved_bytes, f"kept {len(vtk_keep)} OCP-linked VTK files", pruned_paths


def _record_owned_paths(site, dist_info, py_root):
    """Return resolved paths listed in a .dist-info/RECORD safely confined under py_root."""
    record = dist_info / "RECORD"
    if not record.is_file():
        return []
    owned = []
    try:
        with record.open("r", encoding="utf-8", errors="ignore", newline="") as fh:
            for row in csv.reader(fh):
                if not row:
                    continue
                rel = row[0].strip()
                if not rel or rel.startswith("/"):
                    continue
                cand = (site / rel).resolve()
                try:
                    cand.relative_to(py_root.resolve())
                except ValueError:
                    continue
                # Never touch vtkmodules/.dylibs owned by OCP closure.
                if "vtkmodules" in cand.parts:
                    continue
                if cand.exists() or cand.is_symlink():
                    owned.append(cand)
    except OSError:
        pass
    return owned


def _prune_unused_packages(py_root, site, apply, is_windows=False):
    """Remove unused transitive wheel packages + RECORD-owned console scripts (no builder paths)."""
    if not site or not site.is_dir():
        return 0, 0, set()
    unused_packages = UNUSED_PACKAGES if is_windows else (UNUSED_PACKAGES + UNIX_ONLY_UNUSED_PACKAGES)
    unused_dist_prefixes = (
        UNUSED_DIST_PREFIXES if is_windows else (UNUSED_DIST_PREFIXES + UNIX_ONLY_UNUSED_DIST_PREFIXES)
    )
    targets = []
    record_files = set()
    for child in sorted(site.iterdir()):
        lower = child.name.lower()
        if lower.endswith((".dist-info", ".egg-info")) and any(lower.startswith(pref) for pref in unused_dist_prefixes):
            for owned in _record_owned_paths(site, child, py_root):
                if owned.is_file() or owned.is_symlink():
                    record_files.add(owned)
            targets.append(child)
        elif lower.startswith("matplotlib") and lower.endswith(".pth"):
            targets.append(child)

    for name in unused_packages:
        p = site / name
        if p.exists() or p.is_symlink():
            targets.append(p)

    # Also remove known broken console scripts even if dist-info was already pruned previously.
    script_names = (
        "fonttools", "pyftmerge", "pyftsubset", "ttx",
        "cython", "cythonize", "cygdb",
        "autopep8", "pycodestyle", "meson",
    )
    script_dirs = [d for d in ((py_root / "bin", py_root / "Scripts") if py_root else ()) if d.is_dir()]
    for sdir in script_dirs:
        suffixes = ("", ".exe", "-script.py") if is_windows else ("",)
        for script_name in script_names:
            for suf in suffixes:
                sp = sdir / (script_name + suf)
                if sp.exists() or sp.is_symlink():
                    record_files.add(sp)

    removed = 0
    saved = 0
    pruned_roots = set(targets)
    # Delete RECORD-owned files outside target directories (e.g. python/bin scripts).
    for rf in sorted(record_files):
        if any(rf == t or t in rf.parents for t in pruned_roots):
            continue
        if rf.exists() or rf.is_symlink():
            saved += _file_size(rf)
            removed += 1
            if apply:
                rf.unlink(missing_ok=True)

    for target in targets:
        if not (target.exists() or target.is_symlink()):
            continue
        saved += _dir_size(target)
        removed += 1
        if apply:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink(missing_ok=True)
    return removed, saved, pruned_roots


def _prune_python_leftovers(app, py_lib, site, py_tag, apply, is_windows=None):
    """Prune verified non-runtime Python leftovers + orphaned/duplicate .pyc caches."""
    if is_windows is None:
        is_windows = _is_windows_install(app)
    removed = 0
    saved = 0
    pruned_roots = set()

    if py_lib and py_lib.is_dir():
        for rel in ("ensurepip", "pydoc_data", "curses", "tkinter", "idlelib", "turtledemo", "test", "lib2to3"):
            p = py_lib / rel
            if p.exists():
                saved += _dir_size(p)
                removed += 1
                pruned_roots.add(p)
                if apply:
                    shutil.rmtree(p)
        turtle_py = py_lib / "turtle.py"
        if turtle_py.is_file() and not turtle_py.is_symlink():
            saved += _file_size(turtle_py)
            removed += 1
            if apply:
                turtle_py.unlink(missing_ok=True)
        for ext_dir, patterns in (
            (py_lib / "lib-dynload", ("_curses*.so", "_tkinter*.so")),
            (py_lib.parent / "DLLs", ("_curses*.pyd", "_tkinter*.pyd", "tcl*.dll", "tk*.dll")),
        ):
            if ext_dir.is_dir():
                for pattern in patterns:
                    for ext_file in sorted(ext_dir.glob(pattern)):
                        if ext_file.is_file() and not ext_file.is_symlink():
                            saved += _file_size(ext_file)
                            removed += 1
                            if apply:
                                ext_file.unlink(missing_ok=True)

    if site and site.is_dir():
        for rel in ("numpy/f2py", "numpy/_core/include", "numpy/core/include"):
            p = site / rel
            if p.exists():
                saved += _dir_size(p)
                removed += 1
                pruned_roots.add(p)
                if apply:
                    shutil.rmtree(p)
        # Drop NumPy internal C test extensions and Pillow's Tkinter extension (Tk is not shipped).
        for pattern in ("numpy/_core/*_tests*.so", "numpy/_core/*_tests*.pyd",
                        "PIL/_imagingtk*.so", "PIL/_imagingtk*.pyd"):
            for ext in sorted(site.glob(pattern)):
                if ext.is_file() and not ext.is_symlink():
                    saved += _file_size(ext)
                    removed += 1
                    if apply:
                        ext.unlink(missing_ok=True)
        # Drop static type stubs (.pyi) and Cython header stubs (.pxd) inside site-packages.
        for stub in list(site.rglob("*.pyi")) + list(site.rglob("*.pxd")):
            if stub.is_file() and not stub.is_symlink():
                if any(stub == r or r in stub.parents for r in pruned_roots):
                    continue
                saved += _file_size(stub)
                removed += 1
                if apply:
                    stub.unlink(missing_ok=True)
        # Remove Windows .exe launchers shipped inside pip/setuptools wheels on macOS/Linux.
        if not is_windows:
            for exe in site.rglob("*.exe"):
                if exe.is_file() and not exe.is_symlink():
                    saved += _file_size(exe)
                    removed += 1
                    if apply:
                        exe.unlink(missing_ok=True)

    resources = _resources_root(app)
    for cache_dir in resources.rglob("__pycache__"):
        if not cache_dir.is_dir() or any(cache_dir == r or r in cache_dir.parents for r in pruned_roots):
            continue
        parent = cache_dir.parent
        for pyc in list(cache_dir.glob("*.pyc")):
            m = _PYC_TAG.search(pyc.name)
            wrong_ver = bool(py_tag and m and m.group(1) != py_tag)
            stem = pyc.name[:m.start()] if m else pyc.stem
            orphan = not (parent / f"{stem}.py").exists()
            # Drop duplicate upstream stdlib .opt-1.pyc / .opt-2.pyc (timestamp-based caches from
            # CPython install) when standard .pyc exists beside it, but preserve PEP 552 CHECKED_HASH
            # (0b11) .opt-1/.opt-2 caches written by angelo_python_bytecode.py for pre-sitecustomize
            # startup modules so `-O`/`-OO` children with a replaced env never write inside the signed app.
            is_opt = ".opt-1.pyc" in pyc.name or ".opt-2.pyc" in pyc.name
            is_checked_hash = False
            if is_opt:
                try:
                    with pyc.open("rb") as fh:
                        hdr = fh.read(8)
                    is_checked_hash = len(hdr) == 8 and hdr[4:8] == b"\x03\x00\x00\x00"
                except OSError:
                    is_checked_hash = False
            dup_opt = (
                py_lib is not None
                and py_lib in pyc.parents
                and is_opt
                and not is_checked_hash
                and (cache_dir / f"{stem}.cpython-{py_tag}.pyc").exists()
            )
            if wrong_ver or orphan or dup_opt:
                saved += _file_size(pyc)
                removed += 1
                if apply:
                    pyc.unlink(missing_ok=True)
    return removed, saved, pruned_roots


def _dedup_materialx_libraries(app, site, apply, is_windows=None):
    """Deduplicate identical MaterialX stdlib copies via relative symlinks (Unix only; WiX MSI does not pack symlinks)."""
    if is_windows is None:
        is_windows = _is_windows_install(app)
    if is_windows:
        return 0, 0
    resources = _resources_root(app)
    canonical = resources / "lib" / "materialx" / "libraries"
    if not canonical.is_dir():
        return 0, 0
    dup_dirs = [resources / "lib" / "usd" / "usdMtlx" / "resources" / "libraries"]
    if site is not None:
        dup_dirs.append(site / "MaterialX" / "libraries")

    saved = 0
    deduped = 0
    for d in dup_dirs:
        if not d.is_dir() or d.is_symlink():
            continue
        # Only replace individual files whose relative path and exact byte contents match canonical.
        for f in sorted(d.rglob("*")):
            if not f.is_file() or f.is_symlink():
                continue
            rel = f.relative_to(d)
            target = canonical / rel
            if not target.is_file() or target.stat().st_size != f.stat().st_size:
                continue
            if f.read_bytes() != target.read_bytes():
                continue
            saved += f.stat().st_size
            deduped += 1
            if apply:
                rel_link = os.path.relpath(target, f.parent)
                f.unlink()
                f.symlink_to(rel_link)
    return deduped, saved


def _prune_non_angelo_locales(app, apply):
    """Optional: keep only locales that ship angelo.mo (20 full Angelo locales)."""
    resources = _resources_root(app)
    removed = 0
    saved = 0
    for locale_dir in sorted(resources.glob("*/datafiles/locale")):
        if not locale_dir.is_dir():
            continue
        for lang_dir in sorted(locale_dir.iterdir()):
            if not lang_dir.is_dir() or lang_dir.name == "languages":
                continue
            lc = lang_dir / "LC_MESSAGES"
            if not lc.is_dir():
                continue
            if not (lc / "angelo.mo").exists() and (lc / "blender.mo").exists():
                saved += _dir_size(lang_dir)
                removed += 1
                if apply:
                    shutil.rmtree(lang_dir)
    return removed, saved


def _strip_one(path, strip_args, apply):
    before = _file_size(path)
    if before < 64 * 1024:
        return 0
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        tmp = Path(tf.name)
    try:
        shutil.copy2(path, tmp)
        os.chmod(tmp, tmp.stat().st_mode | 0o200)
        res = subprocess.run(["strip", *strip_args, str(tmp)], capture_output=True)
        if res.returncode != 0:
            return 0
        after = _file_size(tmp)
        if after >= before - 4096:
            return 0
        if apply:
            mode = path.stat().st_mode
            path.chmod(mode | 0o200)
            try:
                shutil.copyfile(tmp, path)
                subprocess.run(["codesign", "--force", "--sign", "-", str(path)],
                               check=True, capture_output=True)
            finally:
                path.chmod(mode)
        return before - after
    finally:
        tmp.unlink(missing_ok=True)


def _strip_macho_binaries(app, py_root, apply, skip_paths=(), skip_roots=()):
    """Strip local/debug symbols from Angelo + python + dylibs, and full strip standalone codex helpers."""
    if sys.platform != "darwin" or shutil.which("strip") is None:
        return 0, 0

    strip_sx_targets = []
    main_bin = app / "Contents" / "MacOS" / "Angelo"
    if main_bin.is_file() and not main_bin.is_symlink():
        strip_sx_targets.append(main_bin)
    if py_root and (py_root / "bin").is_dir():
        for pybin in sorted((py_root / "bin").glob("python3.*")):
            if pybin.is_file() and not pybin.is_symlink() and pybin.name[len("python3."):].isdigit():
                strip_sx_targets.append(pybin)

    resources = app / "Contents" / "Resources"
    if resources.is_dir():
        for root, _dirs, files in os.walk(resources):
            for name in sorted(files):
                if name.endswith((".dylib", ".so")):
                    p = Path(root) / name
                    if p in skip_paths or any(p == r or r in p.parents for r in skip_roots):
                        continue
                    if not p.is_symlink() and p.is_file():
                        strip_sx_targets.append(p)

    stripped_count = 0
    saved_bytes = 0
    for path in strip_sx_targets:
        delta = _strip_one(path, ["-S", "-x"], apply)
        if delta > 0:
            saved_bytes += delta
            stripped_count += 1

    # Standalone native executables export no symbols for dynamic linking -> full strip safe.
    lite_bin = app / "Contents" / "MacOS" / "angelo-lite"
    if lite_bin.is_file() and not lite_bin.is_symlink():
        delta = _strip_one(lite_bin, [], apply)
        if delta > 0:
            saved_bytes += delta
            stripped_count += 1
    helpers_dir = app / "Contents" / "Helpers"
    if helpers_dir.is_dir():
        for helper_name in ("codex", "codex-code-mode-host", "codex-app-server"):
            hp = helpers_dir / helper_name
            if hp.is_file() and not hp.is_symlink():
                delta = _strip_one(hp, [], apply)
                if delta > 0:
                    saved_bytes += delta
                    stripped_count += 1

    return stripped_count, saved_bytes


def _prune_ocp_vtk_when_native_occt_present(app, site, apply):
    """When minimal native libangelo_occt.dylib is bundled in Contents/Resources/lib/occt/,
    remove the entire 382 MiB monolithic OCP + vtkmodules Python wheel stack cleanly."""
    native_occt = app / "Contents" / "Resources" / "lib" / "occt" / "libangelo_occt.dylib"
    if not native_occt.is_file():
        return None
    pruned_files = 0
    saved_bytes = 0
    skip_roots = set()
    targets = []
    for name in ("OCP", "OCP-stubs", "vtkmodules", "vtk.py"):
        p = site / name
        if p.exists() or p.is_symlink():
            targets.append(p)
    for child in sorted(site.iterdir()):
        low = child.name.lower()
        if low.endswith(".dist-info") and low.startswith(("cadquery_ocp-", "cadquery-ocp-", "ocp-", "vtk-")):
            targets.append(child)
    for p in targets:
        sz = _dir_size(p)
        saved_bytes += sz
        pruned_files += 1
        skip_roots.add(p)
        if apply:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
    return pruned_files, saved_bytes, "replaced by native libangelo_occt.dylib (~36 MiB)", skip_roots


def _hfs_compress_readonly_trees(app, apply):
    """Optional APFS/HFS transparent filesystem compression via ditto --hfsCompression.

    Compresses both read-only resource trees (`datafiles`, `scripts`, `python/lib`) AND
    signed Mach-O payload (`Resources/lib`, `Helpers`, `MacOS/Angelo`). Transparent APFS
    DECMPFS compression preserves Mach-O code signatures and speeds cold page-in on SSDs.
    """
    dir_targets = []
    resources = app / "Contents" / "Resources"
    for ver in sorted(resources.glob("[0-9]*.[0-9]*")):
        for sub in ("datafiles", "scripts", "python/lib", "python/bin"):
            p = ver / sub
            if p.is_dir():
                dir_targets.append(p)
    for extra in (resources / "lib", resources / "text", app / "Contents" / "Helpers", app / "Contents" / "PlugIns"):
        if extra.is_dir():
            dir_targets.append(extra)
    file_targets = []
    main_bin = app / "Contents" / "MacOS" / "Angelo"
    if main_bin.is_file() and not main_bin.is_symlink():
        file_targets.append(main_bin)

    total_targets = len(dir_targets) + len(file_targets)
    if not total_targets:
        return 0, 0
    if not apply:
        return total_targets, 0

    # Re-seal the top-level .app bundle ad-hoc signature BEFORE APFS DECMPFS compression:
    # `codesign` rewrites Mach-O LC_CODE_SIGNATURE (which would decompress MacOS/Angelo if run
    # after), whereas `ditto --hfsCompression` preserves Mach-O bytes & signatures bit-for-bit.
    subprocess.check_call(["codesign", "--force", "--sign", "-", str(app)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    compressed = 0
    for p in dir_targets:
        tmp = p.with_name(p.name + ".hfs_tmp")
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        try:
            subprocess.check_call(["ditto", "--hfsCompression", str(p), str(tmp)])
            backup = p.with_name(p.name + ".hfs_bak")
            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
            p.rename(backup)
            tmp.rename(p)
            shutil.rmtree(backup, ignore_errors=True)
            compressed += 1
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise

    for f in file_targets:
        tmp = f.with_name(f.name + ".hfs_tmp")
        tmp.unlink(missing_ok=True)
        try:
            subprocess.check_call(["ditto", "--hfsCompression", str(f), str(tmp)])
            os.replace(tmp, f)
            compressed += 1
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    verify_bins = [app, main_bin] if main_bin.is_file() else [app]
    lite_bin = app / "Contents" / "MacOS" / "angelo-lite"
    if lite_bin.is_file() and not lite_bin.is_symlink():
        verify_bins.append(lite_bin)
    helpers_dir = app / "Contents" / "Helpers"
    if helpers_dir.is_dir():
        for name in ("codex", "codex-code-mode-host"):
            hp = helpers_dir / name
            if hp.is_file() and not hp.is_symlink():
                verify_bins.append(hp)
    for vb in verify_bins:
        subprocess.check_call(["codesign", "--verify", "--strict", str(vb)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return compressed, 0


_PAK_MAGIC = b"ANGBC01\x00"
_PAK_BLOCK_BYTES = 64 * 1024
# Early bootstrap stdlib modules Python imports before sitecustomize.py installs our path hook.
_PRE_SITECUSTOMIZE_MODS = frozenset({
    "_collections_abc.py",
    "_sitebuiltins.py",
    "abc.py",
    "codecs.py",
    "genericpath.py",
    "io.py",
    "os.py",
    "posixpath.py",
    "site.py",
    "sitecustomize.py",
    "stat.py",
    "ntpath.py",
})


def _is_pre_sitecustomize(rel_posix):
    parts = rel_posix.split("/")
    if not parts:
        return False
    name = parts[-1]
    if name == "sitecustomize.py":
        return True
    if rel_posix.startswith("python/lib/"):
        if "/site-packages/" in rel_posix:
            return False
        if "/encodings/" in rel_posix or "/importlib/" in rel_posix:
            return True
        # Unix layout: python/lib/python3.13/<mod>.py (4 parts); Windows layout: python/lib/<mod>.py (3 parts).
        if (len(parts) == 3 or (len(parts) == 4 and parts[2].startswith("python"))) and name in _PRE_SITECUSTOMIZE_MODS:
            return True
    return False


def _is_hot_bytecode(rel_posix):
    """Hot startup/UI modules use fast zlib (160 MB/s decode); cold modules use dense lzma."""
    if rel_posix.startswith("python/lib/") and "/site-packages/" not in rel_posix:
        return True
    if rel_posix.startswith(("scripts/startup/", "scripts/modules/", "scripts/presets/", "scripts/site/")):
        return True
    if rel_posix.startswith("scripts/addons_core/angelo_agent/"):
        tail = rel_posix[len("scripts/addons_core/angelo_agent/"):]
        if "/" not in tail:
            if tail in (
                "__init__.py", "ui.py", "agent_runtime.py", "product_env.py", "runtime_listing.py",
                "ui_text.py", "display_text.py", "protocol.py", "tls_distrust.py", "main_wake.py",
                "preferences.py", "config.py", "state.py", "session.py",
            ) or tail.startswith(("chat_", "overlay_", "theme", "icons", "panel")):
                return True
    return False


def _read_existing_pak(pak_path, expected_tag):
    """Unpack entries from an existing .angelo_bytecode.pak so re-runs after incremental installs merge cleanly."""
    if not pak_path.is_file():
        return {}
    try:
        with pak_path.open("rb") as fh:
            header = fh.read(24)
            if len(header) != 24 or header[:8] != _PAK_MAGIC:
                return {}
            index_offset, index_comp_len, chunk_count = struct.unpack("<QII", header[8:24])
            fh.seek(index_offset)
            index_raw = zlib.decompress(fh.read(index_comp_len))
            pos = 0
            (tag_len,) = struct.unpack_from("<H", index_raw, pos)
            pos += 2
            tag = index_raw[pos:pos + tag_len].decode("utf-8")
            pos += tag_len
            if tag != expected_tag:
                return {}
            (idx_chunks,) = struct.unpack_from("<I", index_raw, pos)
            pos += 4
            if idx_chunks != chunk_count:
                return {}
            chunks = []
            for _ in range(chunk_count):
                c_off, c_len, codec = struct.unpack_from("<QIB", index_raw, pos)
                pos += 13
                fh.seek(c_off)
                raw = fh.read(c_len)
                if codec == 0:
                    chunks.append(raw)
                elif codec == 1:
                    chunks.append(zlib.decompress(raw))
                elif codec == 2:
                    chunks.append(lzma.decompress(raw))
                else:
                    return {}
            (entry_count,) = struct.unpack_from("<I", index_raw, pos)
            pos += 4
            out = {}
            for _ in range(entry_count):
                (plen,) = struct.unpack_from("<H", index_raw, pos)
                pos += 2
                rel = index_raw[pos:pos + plen].decode("utf-8")
                pos += plen
                cid, off, length = struct.unpack_from("<HII", index_raw, pos)
                pos += 10
                out[rel] = chunks[cid][off:off + length]
            return out
    except Exception:
        return {}


def _write_bytecode_pak(pak_path, cache_tag, entries_dict, cold_codec=1):
    """Write `<version>/.angelo_bytecode.pak` using 64 KiB zlib-9 blocks (hot startup grouped first).

    Using 64 KiB zlib-9 blocks everywhere keeps decode throughput at ~160 MB/s (~0.35 ms/block) with
    zero _lzma import overhead during startup or UI import while saving ~27 MiB physical + ~5,000
    inodes and ~1.8 MiB of CodeResources. Callers/tests may pass `cold_codec=2` for lzma cold tiers.
    """
    hot_items = []
    cold_items = []
    for rel in sorted(entries_dict):
        data = entries_dict[rel]
        if _is_hot_bytecode(rel):
            hot_items.append((rel, data))
        else:
            cold_items.append((rel, data))

    chunk_blobs = []   # [(comp_bytes, codec)]
    entry_index = []   # [(rel, cid, off, length)]

    def emit_tier(items, codec):
        cur = bytearray()
        cur_entries = []
        def flush():
            if not cur:
                return
            cid = len(chunk_blobs)
            raw = bytes(cur)
            if codec == 1:
                comp = zlib.compress(raw, 9)
            elif codec == 2:
                comp = lzma.compress(raw, preset=6)
            else:
                comp = raw
            if len(comp) >= len(raw):
                chunk_blobs.append((raw, 0))
            else:
                chunk_blobs.append((comp, codec))
            for rel_p, off_p, len_p in cur_entries:
                entry_index.append((rel_p, cid, off_p, len_p))
            cur.clear()
            cur_entries.clear()

        for rel_p, data_p in items:
            if cur and len(cur) + len(data_p) > _PAK_BLOCK_BYTES:
                flush()
            off_p = len(cur)
            cur.extend(data_p)
            cur_entries.append((rel_p, off_p, len_p := len(data_p)))
        flush()

    emit_tier(hot_items, 1)
    emit_tier(cold_items, cold_codec)

    tmp = pak_path.with_name(pak_path.name + ".tmp")
    try:
        with tmp.open("wb") as fh:
            fh.write(b"\x00" * 24)
            chunk_meta = []
            for comp, codec in chunk_blobs:
                off = fh.tell()
                fh.write(comp)
                chunk_meta.append((off, len(comp), codec))

            idx = bytearray()
            tag_bytes = cache_tag.encode("utf-8")
            idx.extend(struct.pack("<H", len(tag_bytes)))
            idx.extend(tag_bytes)
            idx.extend(struct.pack("<I", len(chunk_meta)))
            for off, clen, codec in chunk_meta:
                idx.extend(struct.pack("<QIB", off, clen, codec))
            idx.extend(struct.pack("<I", len(entry_index)))
            for rel_p, cid, off_p, len_p in entry_index:
                rb = rel_p.encode("utf-8")
                idx.extend(struct.pack("<H", len(rb)))
                idx.extend(rb)
                idx.extend(struct.pack("<HII", cid, off_p, len_p))
            idx_comp = zlib.compress(bytes(idx), 9)
            idx_off = fh.tell()
            fh.write(idx_comp)
            fh.seek(0)
            fh.write(struct.pack("<8sQII", _PAK_MAGIC, idx_off, len(idx_comp), len(chunk_meta)))
        os.replace(tmp, pak_path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return pak_path.stat().st_size


def _pack_shipped_bytecode(app, py_tag, apply):
    """Pack loose checked-hash .pyc files under scripts/ and python/lib/ into `<version>/.angelo_bytecode.pak`.

    Keeps all .py source files intact on disk (tracebacks, inspect.getsource, tracked-scripts) and keeps
    loose .pyc for early pre-sitecustomize bootstrap modules and .opt-1/.opt-2 startup caches.
    """
    if not py_tag:
        return 0, 0, "skipped (unknown python tag)"
    cache_tag = f"cpython-{py_tag}"
    suffix = f".{cache_tag}.pyc"
    resources = _resources_root(app)
    total_packed = 0
    total_saved = 0
    notes = []

    for ver in sorted(resources.glob("[0-9]*.[0-9]*")):
        if not (ver / "scripts").is_dir() or not (ver / "python" / "lib").is_dir():
            continue
        pak_path = ver / ".angelo_bytecode.pak"
        loose_pycs = []
        loose_bytes = 0
        for sub in ("scripts", "python/lib"):
            root = ver / sub
            if not root.is_dir():
                continue
            for pyc in sorted(root.rglob(f"*{suffix}")):
                if not pyc.is_file() or pyc.is_symlink() or pyc.parent.name != "__pycache__":
                    continue
                if ".opt-" in pyc.name:
                    continue
                stem = pyc.name[:-len(suffix)]
                src = pyc.parent.parent / f"{stem}.py"
                if not src.is_file():
                    continue
                rel_src = src.relative_to(ver).as_posix()
                if _is_pre_sitecustomize(rel_src):
                    continue
                data = pyc.read_bytes()
                # Only pack PEP 552 CHECKED_HASH bytecode (flags == 0b11).
                if len(data) < 16 or data[4:8] != b"\x03\x00\x00\x00":
                    continue
                loose_pycs.append((pyc, rel_src, data))
                loose_bytes += len(data)

        if not loose_pycs:
            if pak_path.is_file():
                notes.append(f"{ver.name}: already packed ({_fmt_mb(pak_path.stat().st_size)})")
            continue

        existing = _read_existing_pak(pak_path, cache_tag)
        # Drop any stale pak entry whose .py source no longer exists.
        merged = {rel: data for rel, data in existing.items() if (ver / rel).is_file()}
        for _pyc, rel_src, data in loose_pycs:
            merged[rel_src] = data

        old_pak_size = _file_size(pak_path)
        if apply:
            new_pak_size = _write_bytecode_pak(pak_path, cache_tag, merged)
            # Verify round-trip readback before removing loose .pyc files.
            verified = _read_existing_pak(pak_path, cache_tag)
            if len(verified) != len(merged):
                raise RuntimeError(f"bytecode pak verification failed: {len(verified)} != {len(merged)}")
            touched_dirs = set()
            for pyc, _rel_src, _data in loose_pycs:
                touched_dirs.add(pyc.parent)
                pyc.unlink(missing_ok=True)
            for d in sorted(touched_dirs, reverse=True):
                try:
                    d.rmdir()
                except OSError:
                    pass
            saved = max(0, loose_bytes + old_pak_size - new_pak_size)
            notes.append(f"{ver.name}: {len(merged)} modules in {_fmt_mb(new_pak_size)} pak")
        else:
            # Conservative estimate (~0.42x for 64 KiB zlib-9) for dry-run.
            est_pak = int(sum(len(d) for d in merged.values()) * 0.42)
            saved = max(0, loose_bytes + old_pak_size - est_pak)
            notes.append(f"{ver.name}: ~{len(merged)} modules -> ~{_fmt_mb(est_pak)} pak")

        total_packed += len(loose_pycs)
        total_saved += saved

    return total_packed, total_saved, "; ".join(notes) if notes else "nothing to pack"


def _ensure_sealed_bytecode(app, apply):
    """Ensure `<version>/.angelo_sealed_bytecode` exists when checked-hash .pyc files are shipped."""
    resources = _resources_root(app)
    sealed = 0
    for ver in sorted(resources.glob("[0-9]*.[0-9]*")):
        if not (ver / "scripts").is_dir() or not (ver / "python").is_dir():
            continue
        marker = ver / ".angelo_sealed_bytecode"
        if not marker.exists():
            if apply:
                marker.write_text("sealed-checked-hash\n", encoding="utf-8")
            sealed += 1
    return sealed


def main(argv=None):
    parser = argparse.ArgumentParser(description="Prune unused payload and strip local symbols in Angelo.app.")
    parser.add_argument("app", type=Path, help="Path to Angelo.app bundle")
    parser.add_argument("--apply", action="store_true", help="Apply changes (default is dry-run)")
    parser.add_argument("--skip-strip", action="store_true", help="Skip Mach-O symbol stripping")
    parser.add_argument("--skip-vtk", action="store_true", help="Skip OCP->vtkmodules closure pruning")
    parser.add_argument("--skip-pack-bytecode", action="store_true",
                        help="Keep loose __pycache__/*.pyc files instead of packing into .angelo_bytecode.pak")
    parser.add_argument("--prune-locales", action="store_true",
                        help="Keep only the 20 locales with angelo.mo (-36.6 MiB)")
    parser.add_argument("--hfs-compress", action="store_true",
                        help="Apply transparent APFS/HFS filesystem compression (ditto --hfsCompression) to read-only resources")
    args = parser.parse_args(argv)

    app = args.app.resolve()
    is_macos_bundle = (app / "Contents").is_dir()
    if not is_macos_bundle and not any(app.glob("[0-9]*.[0-9]*/python")):
        print(f"prune_app_bundle: not a macOS app bundle or portable Angelo install: {app}", file=sys.stderr)
        return 2
    is_windows = _is_windows_install(app)

    mode_label = "APPLY" if args.apply else "DRY-RUN"
    before_total = _dir_size(app)
    py_root, py_lib, site, py_tag = _find_python_info(app)
    print(f"[{mode_label}] {app} (before: {_fmt_mb(before_total)})")

    total_saved = 0
    skip_paths = set()
    skip_roots = set()
    if not args.skip_vtk and site is not None and is_macos_bundle and sys.platform == "darwin":
        native_res = _prune_ocp_vtk_when_native_occt_present(app, site, args.apply)
        if native_res is not None:
            n_vtk, b_vtk, note, occt_roots = native_res
            skip_roots |= occt_roots
            total_saved += b_vtk
            print(f"  1. OCP/VTK -> native  : {n_vtk:4d} entries pruned, saved {_fmt_mb(b_vtk):>10s} ({note})")
        else:
            n_vtk, b_vtk, note, skip_paths = _prune_vtk_closure(site, args.apply)
            total_saved += b_vtk
            print(f"  1. vtkmodules closure : {n_vtk:4d} files pruned, saved {_fmt_mb(b_vtk):>10s} ({note})")
    else:
        print("  1. vtkmodules closure : skipped")

    n_pkg, b_pkg, pkg_roots = _prune_unused_packages(py_root, site, args.apply, is_windows=is_windows)
    skip_roots |= pkg_roots
    total_saved += b_pkg
    print(f"  2. unused packages    : {n_pkg:4d} entries pruned, saved {_fmt_mb(b_pkg):>10s}")

    n_left, b_left, left_roots = _prune_python_leftovers(
        app, py_lib, site, py_tag, args.apply, is_windows=is_windows)
    skip_roots |= left_roots
    total_saved += b_left
    print(f"  3. Python leftovers   : {n_left:4d} entries pruned, saved {_fmt_mb(b_left):>10s}")

    n_mtlx, b_mtlx = _dedup_materialx_libraries(app, site, args.apply, is_windows=is_windows)
    total_saved += b_mtlx
    print(f"  4. MaterialX dedup    : {n_mtlx:4d} files symlinked, saved {_fmt_mb(b_mtlx):>10s}")

    if args.prune_locales:
        n_loc, b_loc = _prune_non_angelo_locales(app, args.apply)
        total_saved += b_loc
        print(f"  5. non-Angelo locales : {n_loc:4d} locales pruned, saved {_fmt_mb(b_loc):>10s}")
    else:
        print("  5. non-Angelo locales : kept (pass --prune-locales to drop 30 non-Angelo locales)")

    if not args.skip_strip and is_macos_bundle and sys.platform == "darwin":
        n_str, b_str = _strip_macho_binaries(app, py_root, args.apply,
                                             skip_paths=skip_paths, skip_roots=skip_roots)
        total_saved += b_str
        print(f"  6. strip Mach-O bins  : {n_str:4d} binaries stripped, saved {_fmt_mb(b_str):>10s}")
    else:
        print("  6. strip Mach-O bins  : skipped")

    if not args.skip_pack_bytecode:
        n_pak, b_pak, pak_note = _pack_shipped_bytecode(app, py_tag, args.apply)
        total_saved += b_pak
        print(f"  7. pack bytecode      : {n_pak:4d} .pyc packed, saved {_fmt_mb(b_pak):>10s} ({pak_note})")
    else:
        print("  7. pack bytecode      : skipped")

    n_seal = _ensure_sealed_bytecode(app, args.apply)
    if n_seal:
        print(f"  8. sealed bytecode    : {n_seal:4d} version folder(s) sealed (.angelo_sealed_bytecode)")

    if args.hfs_compress and is_macos_bundle and sys.platform == "darwin":
        n_hfs, _ = _hfs_compress_readonly_trees(app, args.apply)
        print(f"  9. APFS/HFS compress  : {n_hfs:4d} trees/binaries compressed (transparent DECMPFS)")

    after_total = _dir_size(app) if args.apply else (before_total - total_saved)
    print(f"[{mode_label}] Summary: {_fmt_mb(before_total)} -> {_fmt_mb(after_total)} (saved {_fmt_mb(total_saved)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
