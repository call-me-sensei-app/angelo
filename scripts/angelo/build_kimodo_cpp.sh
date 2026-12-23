#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Build a self-contained Angelo kimodo.cpp (GGML) bundle for macOS Apple Silicon (Metal),
# Linux (Vulkan/CPU), or Windows (MSYS/Git Bash + CMake), and emit a fail-closed SHA-256
# manifest.json ready for Motion from Words -> Import Bundle Folder.
#
# Usage:
#   scripts/angelo/build_kimodo_cpp.sh --src /path/to/kimodo.cpp --out /path/to/bundle \
#       [--models-dir /path/to/gguf-models] [--backend auto|metal|vulkan|cpu]

set -euo pipefail

SRC=""
OUT=""
MODELS_DIR=""
BACKEND="auto"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --src) SRC="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --models-dir) MODELS_DIR="$2"; shift 2 ;;
    --backend) BACKEND="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "$SRC" || -z "$OUT" ]]; then
  echo "Usage: $0 --src <kimodo.cpp-dir> --out <bundle-dir> [--models-dir <dir>] [--backend auto|metal|vulkan|cpu]" >&2
  exit 2
fi

UNAME_S="$(uname -s)"
UNAME_M="$(uname -m)"
if [[ "$BACKEND" == "auto" ]]; then
  if [[ "$UNAME_S" == "Darwin" && "$UNAME_M" == "arm64" ]]; then
    BACKEND="metal"
  elif [[ "$UNAME_S" == "Linux" || "$UNAME_S" == MINGW* || "$UNAME_S" == MSYS* ]]; then
    BACKEND="vulkan"
  else
    BACKEND="cpu"
  fi
fi

CMAKE_FLAGS=(-G Ninja -DCMAKE_BUILD_TYPE=Release)
case "$BACKEND" in
  metal)  CMAKE_FLAGS+=(-DGGML_METAL=ON -DKIMODO_ENABLE_METAL=ON -DGGML_VULKAN=OFF -DKIMODO_ENABLE_VULKAN=OFF) ;;
  vulkan) CMAKE_FLAGS+=(-DGGML_VULKAN=ON -DKIMODO_ENABLE_VULKAN=ON -DGGML_METAL=OFF) ;;
  cpu)    CMAKE_FLAGS+=(-DGGML_METAL=OFF -DKIMODO_ENABLE_METAL=OFF -DGGML_VULKAN=OFF -DKIMODO_ENABLE_VULKAN=OFF) ;;
  *) echo "Unsupported backend: $BACKEND" >&2; exit 2 ;;
esac

BUILD_DIR="${SRC}/build-angelo-${BACKEND}"
cmake -S "$SRC" -B "$BUILD_DIR" "${CMAKE_FLAGS[@]}"
cmake --build "$BUILD_DIR" --config Release

mkdir -p "$OUT"
FOUND_BIN=""
for cand in kmd-generate kmd-generate.exe kimodo-cli kimodo-cli.exe kimodo kimodo.exe; do
  found="$(find "$BUILD_DIR" -maxdepth 4 -type f -name "$cand" | head -n 1 || true)"
  if [[ -n "$found" ]]; then
    cp "$found" "$OUT/$cand"
    chmod +x "$OUT/$cand" || true
    FOUND_BIN="$OUT/$cand"
    break
  fi
done

if [[ -z "$FOUND_BIN" ]]; then
  echo "ERROR: kimodo.cpp build did not produce kmd-generate or kimodo-cli in $BUILD_DIR" >&2
  exit 1
fi

# Package shared GGML/kimodo runtime libraries and upstream license notices when present.
while IFS= read -r lib; do
  [[ -n "$lib" ]] && cp "$lib" "$OUT/"
done < <(find "$BUILD_DIR" -maxdepth 4 -type f \( -name "libkimodo*.dylib" -o -name "libggml*.dylib" -o -name "libkimodo*.so*" -o -name "libggml*.so*" -o -name "*kimodo*.dll" -o -name "*ggml*.dll" \) 2>/dev/null || true)

for doc in LICENSE LICENSE.txt LICENSE.md NOTICE NOTICE.txt; do
  [[ -f "$SRC/$doc" ]] && cp "$SRC/$doc" "$OUT/$doc"
done

if [[ -n "$MODELS_DIR" && -d "$MODELS_DIR" ]]; then
  cp -R "$MODELS_DIR"/. "$OUT"/
fi

python3 - "$OUT" "$BACKEND" "$MODELS_DIR" <<'PY'
import hashlib, json, sys
from pathlib import Path

root = Path(sys.argv[1])
backend = sys.argv[2]
require_models = bool(sys.argv[3])
files = {}
for path in sorted(root.rglob("*")):
    if not path.is_file() or path.is_symlink() or path.name == "manifest.json":
        continue
    rel = path.relative_to(root).as_posix()
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    files[rel] = {"size": path.stat().st_size, "sha256": h.hexdigest()}

if require_models:
    has_tok = any(Path(r).name.lower() in {"tokenizer.gguf", "tokenizer.json", "tokenizer.model"} for r in files)
    ggufs = [r for r in files if r.lower().endswith(".gguf") and Path(r).name.lower() != "tokenizer.gguf"]
    if not has_tok or len(ggufs) < 1:
        print("ERROR: bundle is missing required GGUF models or tokenizer", file=sys.stderr)
        sys.exit(1)

manifest = {
    "engine": "kimodo_ggml",
    "backend": backend,
    "supports_constraints": False,
    "supports_multi_prompt": False,
    "files": files,
}
(root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"Wrote {root / 'manifest.json'} ({len(files)} files, backend={backend})")
PY
