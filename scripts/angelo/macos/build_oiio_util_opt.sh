#!/usr/bin/env bash
# Reproducible builder for Angelo's lazy-ustring libOpenImageIO_Util.dylib overlay.
# Never modifies lib53.noindex; writes output to OVERLAY_DIR/lib/libOpenImageIO_Util.dylib.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
WORKSPACE_ROOT="${ANGELO_WORKSPACE_ROOT:-$(cd "$REPO_ROOT/../.." && pwd)}"
LIB53="${ANGELO_LIB53:-$WORKSPACE_ROOT/lib53.noindex/macos_arm64}"
WORKDIR="${ANGELO_DEPS_WORKDIR:-$WORKSPACE_ROOT/build-v300-deps-opt.noindex}"
OVERLAY_LIB="$WORKDIR/overlay/lib"
PATCH_DIR="$REPO_ROOT/build_files/build_environment/patches"
ANGELO_PATCH="$SCRIPT_DIR/patches/oiio_lazy_ustring.patch"

OIIO_VERSION="3.1.16.0"
ROBINMAP_VERSION="1.3.0"

mkdir -p "$WORKDIR/src" "$WORKDIR/build/oiio_util" "$OVERLAY_LIB"

OIIO_SRC="$WORKDIR/src/OpenImageIO-${OIIO_VERSION}"
if [ ! -d "$OIIO_SRC" ]; then
  curl -L --fail --retry 3 -o "$WORKDIR/src/oiio.tar.gz" \
    "https://github.com/AcademySoftwareFoundation/OpenImageIO/archive/refs/tags/v${OIIO_VERSION}.tar.gz"
  tar -xzf "$WORKDIR/src/oiio.tar.gz" -C "$WORKDIR/src"
  rm -f "$WORKDIR/src/oiio.tar.gz"
  for p in openimageio.diff openimageio_dds_3d_5133.diff openimageio_psd.diff; do
    if [ -f "$PATCH_DIR/$p" ]; then
      patch -p1 -N -d "$OIIO_SRC" < "$PATCH_DIR/$p"
    fi
  done
  patch -p1 -N -d "$OIIO_SRC" < "$ANGELO_PATCH"
fi

ROBIN_SRC="$WORKDIR/src/robin-map-${ROBINMAP_VERSION}"
if [ ! -d "$ROBIN_SRC" ]; then
  curl -L --fail --retry 3 -o "$WORKDIR/src/robinmap.tar.gz" \
    "https://github.com/Tessil/robin-map/archive/refs/tags/v${ROBINMAP_VERSION}.tar.gz"
  tar -xzf "$WORKDIR/src/robinmap.tar.gz" -C "$WORKDIR/src"
  rm -f "$WORKDIR/src/robinmap.tar.gz"
fi

SRCS=(
  argparse.cpp benchmark.cpp errorhandler.cpp farmhash.cpp filesystem.cpp
  fmath.cpp filter.cpp hashes.cpp paramlist.cpp plugin.cpp SHA1.cpp
  strutil.cpp sysutil.cpp thread.cpp timer.cpp typedesc.cpp ustring.cpp xxhash.cpp
)

CXXFLAGS=(
  -std=c++20 -O3 -mcpu=apple-m1 -fPIC
  -mmacosx-version-min=13.0
  -ffile-prefix-map="$WORKDIR/src"=oiio-src
  -fmacro-prefix-map="$WORKDIR/src"=oiio-src
  -ffile-prefix-map="$LIB53"=lib53
  -fmacro-prefix-map="$LIB53"=lib53
  -fvisibility=hidden -fvisibility-inlines-hidden
  -DNDEBUG -DOpenImageIO_EXPORTS -DOIIO_INTERNALIZE_FMT=1 -DUSE_TBB=1
  -I"$LIB53/openimageio/include"
  -I"$OIIO_SRC/src/include"
  -I"$ROBIN_SRC/include"
  -I"$LIB53/imath/include"
  -I"$LIB53/tbb/include"
  -I"$LIB53/fmt/include"
  -Wno-deprecated-declarations
)

OBJS=()
for s in "${SRCS[@]}"; do
  obj="$WORKDIR/build/oiio_util/${s%.cpp}.o"
  OBJS+=("$obj")
  clang++ "${CXXFLAGS[@]}" -c "$OIIO_SRC/src/libutil/$s" -o "$obj" &
done
wait

OUT="$OVERLAY_LIB/libOpenImageIO_Util.dylib"
clang++ -dynamiclib -mmacosx-version-min=13.0 \
  "${OBJS[@]}" \
  -L"$LIB53/imath/lib" -lImath \
  -L"$LIB53/tbb/lib" -ltbb \
  -Wl,-dead_strip \
  -Wl,-rpath,@loader_path \
  -Wl,-install_name,@rpath/libOpenImageIO_Util.dylib \
  -Wl,-compatibility_version,3.1.0 \
  -Wl,-current_version,3.1.16 \
  -o "$OUT"
strip -S -x "$OUT"
codesign --force --sign - "$OUT"

# Verify 100% exported symbol parity against pristine lib53
MISSING="$(comm -23 \
  <(nm -gU "$LIB53/openimageio/lib/libOpenImageIO_Util.dylib" | awk '{print $NF}' | sort -u) \
  <(nm -gU "$OUT" | awk '{print $NF}' | sort -u) | wc -l | tr -d ' ')"
if [ "$MISSING" != "0" ]; then
  echo "ERROR: $MISSING exported symbols missing from rebuilt libOpenImageIO_Util.dylib" >&2
  exit 1
fi

rm -rf "$OIIO_SRC" "$ROBIN_SRC" "$WORKDIR/build/oiio_util"
echo "Built $OUT ($(du -h "$OUT" | awk '{print $1}'), 0 missing symbols)"
