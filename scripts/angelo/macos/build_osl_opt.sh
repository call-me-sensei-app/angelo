#!/usr/bin/env bash
# Reproducible builder for Angelo's merged, dead-stripped, direct-preprocessor
# liboslexec.dylib + re-exporting liboslcomp.dylib overlay.
# Never modifies lib53.noindex; writes outputs to OVERLAY_DIR/lib/.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
WORKSPACE_ROOT="${ANGELO_WORKSPACE_ROOT:-$(cd "$REPO_ROOT/../.." && pwd)}"
LIB53="${ANGELO_LIB53:-$WORKSPACE_ROOT/lib53.noindex/macos_arm64}"
WORKDIR="${ANGELO_DEPS_WORKDIR:-$WORKSPACE_ROOT/build-v300-deps-opt.noindex}"
OVERLAY_LIB="$WORKDIR/overlay/lib"
PATCH_DIR="$REPO_ROOT/build_files/build_environment/patches"
ANGELO_PATCH="$SCRIPT_DIR/patches/osl_merged_slim.patch"

OSL_VERSION="1.15.6.0"
ROBINMAP_VERSION="1.3.0"
BISON_VERSION="3.8.2"

mkdir -p "$WORKDIR/src" "$WORKDIR/build/osl_merged/exec" "$WORKDIR/build/osl_merged/comp" "$OVERLAY_LIB"

# Locate or build GNU Bison >= 2.7
BISON=""
for cand in "$WORKDIR/build/tools/bin/bison" /opt/homebrew/opt/bison/bin/bison /usr/local/opt/bison/bin/bison; do
  if [ -x "$cand" ]; then
    BISON="$cand"
    break
  fi
done
if [ -z "$BISON" ]; then
  mkdir -p "$WORKDIR/build/bison-build" "$WORKDIR/build/tools"
  curl -L --fail --retry 3 -o "$WORKDIR/build/bison.tar.xz" \
    "https://ftp.gnu.org/gnu/bison/bison-${BISON_VERSION}.tar.xz"
  tar -xJf "$WORKDIR/build/bison.tar.xz" -C "$WORKDIR/build/bison-build"
  rm -f "$WORKDIR/build/bison.tar.xz"
  (
    cd "$WORKDIR/build/bison-build/bison-${BISON_VERSION}"
    ./configure --prefix="$WORKDIR/build/tools" --disable-nls --disable-dependency-tracking --quiet
    make -j12 -s
    make install -s
  )
  rm -rf "$WORKDIR/build/bison-build"
  BISON="$WORKDIR/build/tools/bin/bison"
fi

OSL_SRC="$WORKDIR/src/OpenShadingLanguage-${OSL_VERSION}"
if [ ! -d "$OSL_SRC" ]; then
  curl -L --fail --retry 3 -o "$WORKDIR/src/osl.tar.gz" \
    "https://github.com/AcademySoftwareFoundation/OpenShadingLanguage/archive/refs/tags/v${OSL_VERSION}.tar.gz"
  tar -xzf "$WORKDIR/src/osl.tar.gz" -C "$WORKDIR/src"
  rm -f "$WORKDIR/src/osl.tar.gz"
  for p in osl.diff osl_ptx_version.diff osl_relative_inc_cmake.diff; do
    if [ -f "$PATCH_DIR/$p" ]; then
      patch -p1 -N -d "$OSL_SRC" < "$PATCH_DIR/$p"
    fi
  done
  patch -p1 -N -d "$OSL_SRC" < "$ANGELO_PATCH"
fi

ROBIN_SRC="$WORKDIR/src/robin-map-${ROBINMAP_VERSION}"
if [ ! -d "$ROBIN_SRC" ]; then
  curl -L --fail --retry 3 -o "$WORKDIR/src/robinmap.tar.gz" \
    "https://github.com/Tessil/robin-map/archive/refs/tags/v${ROBINMAP_VERSION}.tar.gz"
  tar -xzf "$WORKDIR/src/robinmap.tar.gz" -C "$WORKDIR/src"
  rm -f "$WORKDIR/src/robinmap.tar.gz"
fi

BUILD="$WORKDIR/build/osl_merged"

# Extract exact LLVM 22.1.7 bitcode blobs from pristine lib53 liboslexec.dylib
python3 - "$LIB53/osl/lib/liboslexec.dylib" "$BUILD/osl_bitcode.cpp" <<'PY'
import subprocess, struct, sys
path, out_cpp = sys.argv[1], sys.argv[2]
out = subprocess.check_output(["otool", "-l", path], text=True)
segs, cur = [], {}
for line in out.splitlines():
    s = line.strip()
    if s == "cmd LC_SEGMENT_64":
        if cur: segs.append(cur)
        cur = {}
    elif s.startswith("vmaddr "): cur["vm"] = int(s.split()[1], 16)
    elif s.startswith("fileoff "): cur["foff"] = int(s.split()[1])
    elif s.startswith("filesize "): cur["fsz"] = int(s.split()[1])
if cur: segs.append(cur)
def vm2off(addr):
    for g in segs:
        if "vm" in g and g["vm"] <= addr < g["vm"] + g["fsz"]:
            return g["foff"] + (addr - g["vm"])
    raise RuntimeError(hex(addr))
nm_out = subprocess.check_output(["nm", path], text=True)
syms = {}
for line in nm_out.splitlines():
    p = line.split()
    if len(p) == 3 and p[2] in ("_osl_llvm_compiled_ops_block", "_osl_llvm_compiled_ops_size",
                                "_osl_llvm_compiled_rs_dependent_ops_block", "_osl_llvm_compiled_rs_dependent_ops_size"):
        syms[p[2]] = int(p[0], 16)
data = open(path, "rb").read()
with open(out_cpp, "w") as f:
    for base in ("osl_llvm_compiled_ops", "osl_llvm_compiled_rs_dependent_ops"):
        boff = vm2off(syms["_" + base + "_block"])
        soff = vm2off(syms["_" + base + "_size"])
        sz = struct.unpack("<i", data[soff:soff+4])[0]
        blob = data[boff:boff+sz]
        assert blob[:4] == b"\xde\xc0\x17\x0b", f"bad magic for {base}"
        f.write(f"unsigned char {base}_block[{sz}] = {{\n")
        for i in range(0, sz, 24):
            f.write("  " + ",".join(str(b) for b in blob[i:i+24]) + ",\n")
        f.write(f"}};\nint {base}_size = {sz};\n\n")
PY

"$BISON" -d -p oso -o "$BUILD/exec/osogram.cpp" "$OSL_SRC/src/liboslexec/osogram.y"
/usr/bin/flex --prefix=oso -o "$BUILD/exec/osolex.cpp" "$OSL_SRC/src/liboslexec/osolex.l"
"$BISON" -d -p osl -o "$BUILD/comp/oslgram.cpp" "$OSL_SRC/src/liboslcomp/oslgram.y"
/usr/bin/flex --prefix=osl -o "$BUILD/comp/osllex.cpp" "$OSL_SRC/src/liboslcomp/osllex.l"

# Provide a sanitized copy of OSL/oslversion.h without any upstream builder /Users/... path.
mkdir -p "$BUILD/include/OSL"
sed 's|#define OSL_SHADER_INSTALL_DIR ".*"|#define OSL_SHADER_INSTALL_DIR ""|' \
  "$LIB53/osl/include/OSL/oslversion.h" > "$BUILD/include/OSL/oslversion.h"

COMMON_FLAGS=(
  -std=c++17 -Oz -mcpu=apple-m1 -fPIC
  -mmacosx-version-min=13.0
  -ffile-prefix-map="$WORKDIR/src"=osl-src
  -fmacro-prefix-map="$WORKDIR/src"=osl-src
  -ffile-prefix-map="$BUILD"=osl-build
  -fmacro-prefix-map="$BUILD"=osl-build
  -ffile-prefix-map="$LIB53"=lib53
  -fmacro-prefix-map="$LIB53"=lib53
  -fvisibility=hidden -fvisibility-inlines-hidden
  -DNDEBUG -DOSL_EXPORTS -DOSL_LLVM_VERSION=221
  -DOSL_LLVM_FULL_VERSION=\"22.1.7\"
  -DCUDA_TARGET_ARCH=\"\" -DOSL_CUDA_VERSION=\"\" -DOSL_OPTIX_VERSION=\"\"
  -D__STDC_LIMIT_MACROS -D__STDC_CONSTANT_MACROS
  -Dosoparse=OSL_v1_15_osoparse -Doslparse=OSL_v1_15_oslparse
  -I"$BUILD/include"
  -I"$LIB53/osl/include"
  -I"$OSL_SRC/src/include"
  -I"$OSL_SRC/src/liboslexec"
  -I"$OSL_SRC/src/liboslcomp"
  -I"$BUILD/exec"
  -I"$BUILD/comp"
  -I"$LIB53/openimageio/include"
  -I"$LIB53/imath/include"
  -I"$LIB53/fmt/include"
  -I"$LIB53/pugixml/include"
  -I"$LIB53/llvm/include"
  -I"$ROBIN_SRC/include"
  -Wno-deprecated-declarations -Wno-unused-function -Wno-unneeded-internal-declaration
)

EXEC_SRCS=(
  shadingsys.cpp closure.cpp dictionary.cpp context.cpp instance.cpp
  loadshader.cpp master.cpp opcolor.cpp opfmt.cpp opmatrix.cpp opmessage.cpp
  opnoise.cpp opspline.cpp opstring.cpp optexture.cpp oslexec.cpp
  pointcloud.cpp rendservices.cpp constfold.cpp runtimeoptimize.cpp typespec.cpp
  lpexp.cpp lpeparse.cpp automata.cpp accum.cpp opclosure.cpp shadeimage.cpp
  backendllvm.cpp llvm_gen.cpp llvm_instance.cpp llvm_util.cpp rs_fallback.cpp
  journal.cpp
)
COMP_SRCS=(ast.cpp codegen.cpp oslcomp.cpp symtab.cpp typecheck.cpp)

run_bg() {
  while [ "$(jobs -r | wc -l)" -ge 12 ]; do sleep 0.05; done
  "$@" &
}

for s in "${EXEC_SRCS[@]}"; do
  obj="$BUILD/exec/${s%.cpp}.o"
  if [ "$s" = "llvm_util.cpp" ]; then
    run_bg clang++ "${COMMON_FLAGS[@]}" -fno-rtti -c "$OSL_SRC/src/liboslexec/$s" -o "$obj"
  else
    run_bg clang++ "${COMMON_FLAGS[@]}" -c "$OSL_SRC/src/liboslexec/$s" -o "$obj"
  fi
done
for s in "${COMP_SRCS[@]}"; do
  obj="$BUILD/comp/${s%.cpp}.o"
  if [ "$s" = "oslcomp.cpp" ]; then
    run_bg clang++ "${COMMON_FLAGS[@]}" -fno-rtti -c "$OSL_SRC/src/liboslcomp/$s" -o "$obj"
  else
    run_bg clang++ "${COMMON_FLAGS[@]}" -c "$OSL_SRC/src/liboslcomp/$s" -o "$obj"
  fi
done
for gen in "$BUILD/exec/osogram.cpp" "$BUILD/exec/osolex.cpp" "$BUILD/comp/oslgram.cpp" "$BUILD/comp/osllex.cpp" "$BUILD/osl_bitcode.cpp"; do
  run_bg clang++ "${COMMON_FLAGS[@]}" -c "$gen" -o "${gen%.cpp}.o"
done
wait

{
  nm -gU "$LIB53/osl/lib/liboslexec.dylib" | awk '{print $NF}' | grep -E 'OSL|osl_' | grep -v 'clang'
  nm -gU "$LIB53/osl/lib/liboslcomp.dylib" | awk '{print $NF}' | grep -E 'OSL|osl_' | grep -v 'clang'
} | sort -u > "$BUILD/osl.exports"

CLANG_LIBS=()
for c in clangFrontend clangLex clangEdit clangBasic clangSupport; do
  [ -f "$LIB53/llvm/lib/lib${c}.a" ] && CLANG_LIBS+=("$LIB53/llvm/lib/lib${c}.a")
done
LLVM_LIBS=($("$LIB53/llvm/bin/llvm-config" --libfiles --link-static | tr ' ' '\n' | grep -v 'libLLVMARM'))

OIIO_UTIL_DIR="$LIB53/openimageio/lib"
[ -f "$OVERLAY_LIB/libOpenImageIO_Util.dylib" ] && OIIO_UTIL_DIR="$OVERLAY_LIB"

OUT_EXEC="$OVERLAY_LIB/liboslexec.dylib"
OUT_COMP="$OVERLAY_LIB/liboslcomp.dylib"

clang++ -dynamiclib -mmacosx-version-min=13.0 \
  "$BUILD/exec/"*.o "$BUILD/comp/"*.o "$BUILD/osl_bitcode.o" \
  "${CLANG_LIBS[@]}" "${LLVM_LIBS[@]}" \
  "$LIB53/pugixml/lib/libpugixml.a" "$LIB53/xml2/lib/libxml2.a" \
  -L"$LIB53/osl/lib" -loslquery -loslnoise \
  -L"$LIB53/openimageio/lib" -lOpenImageIO \
  -L"$OIIO_UTIL_DIR" -lOpenImageIO_Util \
  -L"$LIB53/imath/lib" -lImath \
  -lz -lm -lcurses \
  -Wl,-dead_strip \
  -Wl,-rpath,@loader_path \
  -Wl,-exported_symbols_list,"$BUILD/osl.exports" \
  -Wl,-install_name,@rpath/liboslexec.dylib \
  -Wl,-compatibility_version,1.15.0 \
  -Wl,-current_version,1.15.6 \
  -o "$OUT_EXEC"
strip -S -x "$OUT_EXEC"
codesign --force --sign - "$OUT_EXEC"

clang++ -dynamiclib -mmacosx-version-min=13.0 \
  -Wl,-rpath,@loader_path \
  -Wl,-reexport_library,"$OUT_EXEC" \
  -Wl,-install_name,@rpath/liboslcomp.dylib \
  -Wl,-compatibility_version,1.15.0 \
  -Wl,-current_version,1.15.6 \
  -x c /dev/null -o "$OUT_COMP"
codesign --force --sign - "$OUT_COMP"

MISSING="$(comm -23 "$BUILD/osl.exports" <(nm -gU "$OUT_EXEC" | awk '{print $NF}' | sort -u) | wc -l | tr -d ' ')"
if [ "$MISSING" != "0" ]; then
  echo "ERROR: $MISSING OSL symbols missing from rebuilt liboslexec.dylib" >&2
  exit 1
fi

rm -rf "$OSL_SRC" "$ROBIN_SRC" "$BUILD"
echo "Built $OUT_EXEC ($(du -h "$OUT_EXEC" | awk '{print $1}')) + $OUT_COMP ($(du -h "$OUT_COMP" | awk '{print $1}'))"
