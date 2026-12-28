#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Compile Angelo's minimal VTK-free native OpenCASCADE shared library (`libangelo_occt.so`)
# on Linux and bundle its transitive non-system ELF `.so` closure into `<out_dir>` with
# `$ORIGIN` RUNPATH, deduplicated TBB against `<out_dir>/..`, and stripped debug symbols.
#
# Usage:
#   scripts/angelo/build_occt_helper_linux.sh <out_dir>
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 <out_dir>" >&2
  exit 2
fi

SOURCE="$(cd "$(dirname "$0")/../.." && pwd)"
OUT_DIR="$1"
OCCT_PREFIX="${ANGELO_OCCT_PREFIX:-/usr}"
if [[ ! -d "$OCCT_PREFIX/include/opencascade" && -d "/usr/local/include/opencascade" ]]; then
  OCCT_PREFIX="/usr/local"
fi
if [[ ! -d "$OCCT_PREFIX/include/opencascade" ]]; then
  echo "OpenCASCADE headers not found under $OCCT_PREFIX/include/opencascade (set ANGELO_OCCT_PREFIX)." >&2
  exit 1
fi

mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"

TMP_BUILD="$(mktemp -d "${TMPDIR:-/tmp}/angelo-occt-linux.XXXXXX")"
trap 'rm -rf "$TMP_BUILD"' EXIT

echo "Building minimal native libangelo_occt.so from $OCCT_PREFIX..."
CMAKE_ARGS=(
  -S "$SOURCE/intern/angelo_occt"
  -B "$TMP_BUILD"
  -DCMAKE_BUILD_TYPE=Release
  "-DCMAKE_PREFIX_PATH=$OCCT_PREFIX"
  "-DCMAKE_CXX_FLAGS=-ffile-prefix-map=$SOURCE=/build/angelo -ffile-prefix-map=$OCCT_PREFIX=/build/occt"
)
if [[ -n "${OpenCASCADE_DIR:-}" ]]; then
  CMAKE_ARGS+=("-DOpenCASCADE_DIR=$OpenCASCADE_DIR")
fi
cmake "${CMAKE_ARGS[@]}"
cmake --build "$TMP_BUILD" --parallel "$(nproc 2>/dev/null || echo 4)"

BUILT_SO="$(find "$TMP_BUILD" -maxdepth 2 -name 'libangelo_occt.so*' -type f | head -n 1)"
if [[ -z "$BUILT_SO" || ! -f "$BUILT_SO" ]]; then
  echo "Failed to locate built libangelo_occt.so in $TMP_BUILD" >&2
  exit 1
fi
cp -f "$BUILT_SO" "$OUT_DIR/libangelo_occt.so"
chmod 755 "$OUT_DIR/libangelo_occt.so"

# Bundle transitive non-system ELF dependencies (excluding glibc/libstdc++/libgcc/X11/GL).
python3 - "$OUT_DIR" << 'PYEOF'
import collections
import os
import pathlib
import re
import shutil
import subprocess
import sys

out_dir = pathlib.Path(sys.argv[1]).resolve()
seed = out_dir / "libangelo_occt.so"

SYSTEM_PREFIXES = (
    "linux-vdso", "ld-linux", "libc.so", "libm.so", "libdl.so", "librt.so",
    "libpthread.so", "libstdc++.so", "libgcc_s.so", "libz.so",
    "libX11.so", "libXext.so", "libGL.so", "libGLX.so", "libOpenGL.so", "libEGL.so",
)

def is_system_lib(name: str) -> bool:
    return any(name.startswith(p) for p in SYSTEM_PREFIXES)

parent_libs = {p.name for p in out_dir.parent.glob("*.so*")} if out_dir.parent.is_dir() else set()

def ldd_deps(path: pathlib.Path):
    out = subprocess.check_output(["ldd", str(path)], text=True, stderr=subprocess.STDOUT)
    deps = []
    for line in out.splitlines():
        m = re.search(r"^\s*([^\s]+)\s+=>\s+([^\s(]+)", line)
        if m:
            deps.append((m.group(1), m.group(2)))
    return deps

copied = {}
queue = collections.deque([seed])
visited = set()

while queue:
    cur = queue.popleft()
    key = str(cur.resolve())
    if key in visited:
        continue
    visited.add(key)
    for soname, resolved in ldd_deps(cur):
        if is_system_lib(soname) or soname in parent_libs or soname == cur.name:
            continue
        if resolved in ("not", ""):
            raise RuntimeError(f"Unresolved ELF dependency {soname} from {cur}")
        src = pathlib.Path(resolved).resolve()
        if not src.is_file():
            raise RuntimeError(f"Missing ELF dependency {src} ({soname}) from {cur}")
        if soname not in copied:
            dst = out_dir / soname
            if dst.exists() or dst.is_symlink():
                dst.unlink()
            shutil.copy2(src, dst)
            os.chmod(dst, 0o755)
            copied[soname] = dst
            queue.append(dst)

has_patchelf = shutil.which("patchelf") is not None
has_strip = shutil.which("strip") is not None
all_bins = [seed] + list(copied.values())
for bin_path in all_bins:
    if has_patchelf:
        subprocess.check_call(["patchelf", "--set-rpath", "$ORIGIN:$ORIGIN/..", str(bin_path)])
    if has_strip:
        subprocess.run(["strip", "--strip-unneeded", str(bin_path)], check=False)

total_bytes = sum(p.stat().st_size for p in all_bins)
print(f"Bundled {len(all_bins)} self-contained OCCT ELF libs in {out_dir} ({total_bytes / (1024 * 1024):.1f} MiB)")
PYEOF
