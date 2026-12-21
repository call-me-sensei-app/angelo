#!/usr/bin/env bash
# Reproducible builder for Angelo's lossless Zstd-compressed libOpenImageDenoise_core.dylib overlay.
# Compresses all 21 embedded fp16 RT weight blobs with 2-byte shuffle + zstd -19 and
# decompresses them on demand in parseTZA() with bit-exact identical output.
# Never modifies lib53.noindex; writes output to OVERLAY_DIR/lib/libOpenImageDenoise_core.dylib.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
WORKSPACE_ROOT="${ANGELO_WORKSPACE_ROOT:-$(cd "$REPO_ROOT/../.." && pwd)}"
LIB53="${ANGELO_LIB53:-$WORKSPACE_ROOT/lib53.noindex/macos_arm64}"
WORKDIR="${ANGELO_DEPS_WORKDIR:-$WORKSPACE_ROOT/build-v300-deps-opt.noindex}"
OVERLAY_LIB="$WORKDIR/overlay/lib"
PATCH_DIR="$REPO_ROOT/build_files/build_environment/patches"
ANGELO_PATCH="$SCRIPT_DIR/patches/oidn_zstd_weights.patch"

OIDN_VERSION="2.5.0"

mkdir -p "$WORKDIR/src" "$WORKDIR/build" "$OVERLAY_LIB"

OIDN_SRC="$WORKDIR/src/oidn-${OIDN_VERSION}"
if [ ! -d "$OIDN_SRC" ]; then
  curl -L --fail --retry 3 -o "$WORKDIR/src/oidn.tar.gz" \
    "https://github.com/RenderKit/oidn/releases/download/v${OIDN_VERSION}/oidn-${OIDN_VERSION}.src.tar.gz"
  tar -xzf "$WORKDIR/src/oidn.tar.gz" -C "$WORKDIR/src"
  rm -f "$WORKDIR/src/oidn.tar.gz"
  if [ -f "$PATCH_DIR/oidn.diff" ]; then
    patch -p1 -N -d "$OIDN_SRC" < "$PATCH_DIR/oidn.diff"
  fi
  patch -p1 -N -d "$OIDN_SRC" < "$ANGELO_PATCH"
fi

BUILD="$WORKDIR/build/oidn_core"
rm -rf "$BUILD"

cmake -G Ninja -S "$OIDN_SRC" -B "$BUILD" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_DEPLOYMENT_TARGET=13.0 \
  -DCMAKE_CXX_FLAGS="-mcpu=apple-m1 -ffile-prefix-map=$WORKDIR/src=oidn-src -fmacro-prefix-map=$WORKDIR/src=oidn-src" \
  -DOIDN_APPS=OFF \
  -DOIDN_FILTER_RT=ON \
  -DOIDN_FILTER_RTLIGHTMAP=OFF \
  -DOIDN_DEVICE_CPU=OFF \
  -DOIDN_DEVICE_METAL=OFF \
  -DOIDN_LIBRARY_VERSIONED=OFF \
  -DANGELO_ZSTD_INCLUDE_DIR="$LIB53/zstd/include" \
  -DANGELO_ZSTD_LIBRARY="$LIB53/zstd/lib/libzstd.a" \
  -DPython_EXECUTABLE="$LIB53/python/bin/python3.13"

cmake --build "$BUILD" --target OpenImageDenoise_core -j12

OUT="$OVERLAY_LIB/libOpenImageDenoise_core.dylib"
clang++ -dynamiclib -mmacosx-version-min=13.0 \
  "$BUILD/core/CMakeFiles/OpenImageDenoise_core.dir/"*.o \
  "$BUILD/CMakeFiles/OpenImageDenoise_weights.dir/weights/"*.o \
  "$BUILD/common/CMakeFiles/OpenImageDenoise_common.dir/"*.o \
  "$LIB53/zstd/lib/libzstd.a" \
  -Wl,-dead_strip \
  -Wl,-rpath,@loader_path \
  -Wl,-unexported_symbol,_ZSTD\* -Wl,-unexported_symbol,_XXH\* \
  -Wl,-unexported_symbol,_HUF\* -Wl,-unexported_symbol,_FSE\* \
  -Wl,-unexported_symbol,_ERR_\* -Wl,-unexported_symbol,_HIST_\* \
  -Wl,-install_name,@rpath/libOpenImageDenoise_core.dylib \
  -Wl,-compatibility_version,0.0.0 \
  -Wl,-current_version,2.5.0 \
  -o "$OUT"
strip -S -x "$OUT"
codesign --force --sign - "$OUT"

MISSING="$(comm -23 \
  <(nm -gU "$LIB53/openimagedenoise/lib/libOpenImageDenoise_core.dylib" | awk '{print $NF}' | sort -u) \
  <(nm -gU "$OUT" | awk '{print $NF}' | sort -u) | wc -l | tr -d ' ')"
if [ "$MISSING" != "0" ]; then
  echo "ERROR: $MISSING exported symbols missing from rebuilt libOpenImageDenoise_core.dylib" >&2
  exit 1
fi

rm -rf "$OIDN_SRC" "$BUILD"
echo "Built $OUT ($(du -h "$OUT" | awk '{print $1}'), 0 missing symbols)"
