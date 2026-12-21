#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Compile Angelo's minimal VTK-free native OpenCASCADE shared library (`libangelo_occt.dylib`)
# and bundle its exact transitive non-system Mach-O dylib closure into `<out_dir>` with
# `@loader_path` install names, zero Homebrew/builder paths, stripped symbols, and ad-hoc codesign.
#
# Usage:
#   scripts/angelo/macos/build_occt_helper.sh <out_dir>
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 <out_dir>" >&2
  exit 2
fi

SOURCE="$(cd "$(dirname "$0")/../../.." && pwd)"
OUT_DIR="$1"
OCCT_PREFIX="${ANGELO_OCCT_PREFIX:-/opt/homebrew/opt/opencascade}"

if [[ ! -d "$OCCT_PREFIX/include/opencascade" || ! -d "$OCCT_PREFIX/lib" ]]; then
  echo "OpenCASCADE headers/libs not found at $OCCT_PREFIX (install with 'brew install opencascade' or set ANGELO_OCCT_PREFIX)." >&2
  exit 1
fi

mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"

echo "Building minimal native libangelo_occt.dylib from $OCCT_PREFIX..."
CXX_BIN="clang++"
CXX_EXTRA_FLAGS=()
if [[ "${ANGELO_USE_COMPILER_TOOLCHAIN:-1}" != "0" && -x "$HOME/.compiler-toolchain/llvm/bin/clang++" ]]; then
  CXX_BIN="$HOME/.compiler-toolchain/llvm/bin/clang++"
  SDK_PATH="$(xcrun --show-sdk-path)"
  CXX_EXTRA_FLAGS+=(-isysroot "$SDK_PATH" -fuse-ld=lld)
fi
"$CXX_BIN" -std=c++17 -O3 -arch arm64 -dynamiclib \
  "${CXX_EXTRA_FLAGS[@]}" \
  -fvisibility=hidden -fvisibility-inlines-hidden \
  -ffile-prefix-map="$SOURCE=/build/angelo" \
  -ffile-prefix-map="$OCCT_PREFIX=/build/occt" \
  -I"$OCCT_PREFIX/include/opencascade" \
  "$SOURCE/intern/angelo_occt/angelo_occt.cpp" \
  -L"$OCCT_PREFIX/lib" \
  -lTKernel -lTKMath -lTKG2d -lTKG3d -lTKGeomBase -lTKBRep \
  -lTKGeomAlgo -lTKTopAlgo -lTKPrim -lTKBO -lTKBool \
  -lTKFillet -lTKOffset -lTKMesh -lTKShHealing \
  -lTKXSBase -lTKDE -lTKDESTEP -lTKDEIGES \
  -Wl,-install_name,@loader_path/libangelo_occt.dylib \
  -Wl,-dead_strip \
  -o "$OUT_DIR/libangelo_occt.dylib"

# Bundle the exact transitive Mach-O dependency closure (zero /opt/homebrew paths, zero VTK).
python3 - "$OUT_DIR" "$OCCT_PREFIX/lib" << 'PYEOF'
import collections
import os
import pathlib
import shutil
import subprocess
import sys

out_dir = pathlib.Path(sys.argv[1]).resolve()
occt_lib = pathlib.Path(sys.argv[2]).resolve()
seed = out_dir / "libangelo_occt.dylib"

def otool_deps(path):
    out = subprocess.check_output(["otool", "-L", str(path)], text=True)
    deps = []
    for line in out.splitlines()[1:]:
        dep = line.strip().split(" (")[0]
        if dep:
            deps.append(dep)
    return deps

def otool_rpaths(path):
    out = subprocess.check_output(["otool", "-l", str(path)], text=True)
    rpaths = []
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if "cmd LC_RPATH" in line:
            for j in range(i + 1, min(i + 5, len(lines))):
                if "path " in lines[j]:
                    rpaths.append(lines[j].strip().split("path ", 1)[1].split(" (")[0])
                    break
    return rpaths

def resolve_dep(dep, src_path):
    if dep.startswith("/usr/lib/") or dep.startswith("/System/"):
        return None
    if dep.startswith("@loader_path/"):
        cand = src_path.parent / dep[len("@loader_path/"):]
        return cand if cand.exists() else None
    if dep.startswith("@rpath/"):
        rel = dep[len("@rpath/"):]
        for base in [src_path.parent, occt_lib, pathlib.Path("/opt/homebrew/lib")]:
            cand = base / rel
            if cand.exists():
                return cand
        return None
    cand = pathlib.Path(dep)
    return cand if cand.exists() else None

for old in list(out_dir.glob("*.dylib")):
    if old.resolve() != seed.resolve():
        old.unlink(missing_ok=True)

# Deduplicate oneTBB against Angelo's bundled parent lib dir (`Contents/Resources/lib/libtbb*.dylib`)
# when present so OCCT shares Angelo's single TBB thread pool & memory arena instead of spinning up
# a second independent TBB runtime.
shared_parent_aliases = {}
if (out_dir.parent / "libtbb.dylib").exists():
    shared_parent_aliases["libtbb.12.dylib"] = "@loader_path/../libtbb.dylib"
if (out_dir.parent / "libtbbmalloc.dylib").exists():
    shared_parent_aliases["libtbbmalloc.2.dylib"] = "@loader_path/../libtbbmalloc.dylib"
for dup_name in shared_parent_aliases:
    dup_path = out_dir / dup_name
    if dup_path.exists() or dup_path.is_symlink():
        dup_path.unlink()

# Collect closure mapping dep_basename -> real source file
copied = {}  # basename -> Path in out_dir
queue = collections.deque([seed])
visited = set()

while queue:
    cur = queue.popleft()
    key = str(cur.resolve())
    if key in visited:
        continue
    visited.add(key)
    for dep in otool_deps(cur):
        if dep.startswith("/usr/lib/") or dep.startswith("/System/"):
            continue
        dep_name = os.path.basename(dep)
        if dep_name == cur.name or dep_name in shared_parent_aliases:
            continue
        resolved = resolve_dep(dep, cur)
        if resolved is None:
            raise RuntimeError(f"Unresolved non-system dylib dependency {dep} from {cur}")
        target = out_dir / dep_name
        if dep_name not in copied:
            if target.exists() or target.is_symlink():
                target.unlink()
            shutil.copy2(resolved.resolve(), target)
            os.chmod(target, 0o755)
            copied[dep_name] = target
            queue.append(target)

# Rewrite all IDs, non-system dependency paths to @loader_path/<basename>, delete foreign rpaths, strip & sign.
all_bins = [seed] + list(copied.values())
for bin_path in all_bins:
    os.chmod(bin_path, 0o755)
    subprocess.check_call(["install_name_tool", "-id", f"@loader_path/{bin_path.name}", str(bin_path)])
    for dep in otool_deps(bin_path):
        if dep.startswith("/usr/lib/") or dep.startswith("/System/"):
            continue
        dep_name = os.path.basename(dep)
        if dep_name == bin_path.name:
            continue
        desired = shared_parent_aliases.get(dep_name, f"@loader_path/{dep_name}")
        if dep != desired:
            subprocess.check_call(["install_name_tool", "-change", dep, desired, str(bin_path)])
    for rp in otool_rpaths(bin_path):
        if rp.startswith("/") and not rp.startswith("/usr/lib"):
            subprocess.run(["install_name_tool", "-delete_rpath", rp, str(bin_path)], check=False)
    subprocess.run(["strip", "-S", "-x", str(bin_path)], check=False)
    subprocess.check_call(["codesign", "--force", "--sign", "-", str(bin_path)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

total_bytes = sum(p.stat().st_size for p in all_bins)
print(f"Bundled {len(all_bins)} self-contained OCCT dylibs in {out_dir} ({total_bytes / (1024 * 1024):.1f} MiB)")
PYEOF
