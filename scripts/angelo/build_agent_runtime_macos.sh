#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later

# Build the agent runtime (the patched Codex) for macOS arm64 from a checkout of the Codex fork.
# Release builds default to 2-stage LLVM Profile-Guided Optimization trained with
# `scripts/angelo/codex_pgo_workload.py`, ThinLTO (`ANGELO_CODEX_LTO=thin`; set `fat` for
# single-unit Fat LTO), `-O3 -mcpu=apple-m1` for C/C++ dependencies, packed dSYMs, and
# `strip -S -x`. Set `ANGELO_CODEX_PGO=0` to skip PGO during quick development builds.
# See doc/angelo/releasing.rst, "Agent runtime".
#
#   build_agent_runtime_macos.sh FORK_CHECKOUT OUT_DIR [BINARY ...]
#
# Both binaries carry Angelo changes. Build them together unless explicitly selecting one for development.
# The code-mode host needs the prebuilt V8 archive for the fork's pinned version.
# Check the finished folder with `release_checks.py agent-runtime OUT_DIR --platform macos`.
set -euo pipefail
SOURCE="$(cd "$(dirname "$0")/../.." && pwd)"
# Never beside another run's timed benchmark trial: refused while it holds this machine's lock (load_guard.py).
python3 "$SOURCE/scripts/angelo/load_guard.py" "agent runtime (Codex) build" || exit $?
if [[ $# -lt 2 ]]; then
  echo "usage: $0 FORK_CHECKOUT OUT_DIR [BINARY ...]" >&2
  exit 2
fi
if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "arm64" ]]; then
  echo "This recipe is for macOS arm64; doc/angelo/releasing.rst describes the Windows build." >&2
  exit 1
fi
FORK="$(cd "$1" && pwd)"
mkdir -p "$2"
OUT="$(cd "$2" && pwd)"
shift 2
BINARIES=("$@")
[[ ${#BINARIES[@]} -gt 0 ]] || BINARIES=(codex codex-code-mode-host)
BIN_ARGS=()
for binary in "${BINARIES[@]}"; do
  BIN_ARGS+=(--bin "$binary")
done
USE_PGO="${ANGELO_CODEX_PGO:-1}"
LTO_MODE="${ANGELO_CODEX_LTO:-thin}"
SLIM_MODE="${ANGELO_CODEX_SLIM:-0}"
LLD_BIN=""
if [[ "${ANGELO_USE_LLD:-1}" == "1" ]]; then
  for cand in "${ANGELO_LLD_PATH:-}" "$HOME/.compiler-toolchain/llvm/bin/ld64.lld"; do
    if [[ -n "$cand" && -x "$cand" ]]; then
      LLD_BIN="$cand"
      break
    fi
  done
fi
PGO_WORKLOAD="${ANGELO_CODEX_PGO_WORKLOAD:-$SOURCE/scripts/angelo/codex_pgo_workload.py}"
PGO_PROFILE_OVERRIDE="${ANGELO_CODEX_PGO_PROFILE:-}"
# Remove local paths from Rust panic locations and native dependencies' __FILE__ strings.
# The last matching Rust mapping wins. Encode each flag separately for paths with spaces.
base_flags="${CARGO_ENCODED_RUSTFLAGS:-}"
if [[ -z "$base_flags" && -n "${RUSTFLAGS:-}" ]]; then
  base_flags="${RUSTFLAGS// /$'\x1f'}"
fi
base_cflags="${CFLAGS:-} -O3 -mcpu=apple-m1"
base_cxxflags="${CXXFLAGS:-} -O3 -mcpu=apple-m1"
for pair in "$HOME=/build/home" "$FORK=/build/codex" "${CARGO_HOME:-$HOME/.cargo}=/build/cargo" \
            "${RUSTUP_HOME:-$HOME/.rustup}=/build/rustup" "${TMPDIR:-/tmp}=/build/tmp/" "$OUT=/build/out"; do
  base_flags="${base_flags:+$base_flags$'\x1f'}--remap-path-prefix=$pair"
  base_cflags="$base_cflags -ffile-prefix-map=$pair"
  base_cxxflags="$base_cxxflags -ffile-prefix-map=$pair"
done
cd "$FORK/codex-rs"
GIT_COMMIT="$(git rev-parse HEAD)"

PGO_WORK=""
PGO_OWNED=0
cleanup_pgo() {
  if [[ "$PGO_OWNED" == "1" && -n "$PGO_WORK" && -d "$PGO_WORK" ]]; then
    rm -rf "$PGO_WORK"
  fi
}
trap cleanup_pgo EXIT

final_flags="$base_flags"
final_cflags="$base_cflags"
final_cxxflags="$base_cxxflags"
if [[ "$USE_PGO" == "1" ]]; then
  if [[ -n "$PGO_PROFILE_OVERRIDE" ]]; then
    PGO_MERGED="$(cd "$(dirname "$PGO_PROFILE_OVERRIDE")" && pwd)/$(basename "$PGO_PROFILE_OVERRIDE")"
    if [[ ! -f "$PGO_MERGED" ]]; then
      echo "ANGELO_CODEX_PGO_PROFILE does not exist: $PGO_PROFILE_OVERRIDE" >&2
      exit 1
    fi
    PGO_WORK="$(dirname "$PGO_MERGED")"
  else
    RUSTC_SYSROOT="$(rustc --print sysroot)"
    LLVM_PROFDATA="$(find "$RUSTC_SYSROOT/lib/rustlib" -maxdepth 4 -type f -name 'llvm-profdata' 2>/dev/null | head -n 1 || true)"
    if [[ -z "$LLVM_PROFDATA" ]]; then
      echo "Missing llvm-profdata in $RUSTC_SYSROOT; install with 'rustup component add llvm-tools' or set ANGELO_CODEX_PGO=0." >&2
      exit 1
    fi
    if [[ -n "${ANGELO_CODEX_PGO_WORK_DIR:-}" ]]; then
      mkdir -p "$ANGELO_CODEX_PGO_WORK_DIR"
      PGO_WORK="$(cd "$ANGELO_CODEX_PGO_WORK_DIR" && pwd)"
    else
      PGO_WORK="$(mktemp -d "${TMPDIR:-/tmp}/angelo-codex-pgo.XXXXXX")"
      PGO_OWNED=1
    fi
    PGO_PROFRAW="$PGO_WORK/profraw"
    PGO_STAGE1="$PGO_WORK/stage1"
    PGO_MERGED="$PGO_WORK/merged.profdata"
    rm -rf "$PGO_PROFRAW"
    mkdir -p "$PGO_PROFRAW" "$PGO_STAGE1"
    # cc-rs inherits `-Cprofile-generate` / `-Cprofile-use` from CARGO_ENCODED_RUSTFLAGS into Clang.
    # Apple Clang uses a different LLVM major version than rustc's bundled LLVM (e.g. LLVM 21 64-byte
    # __llvm_prf_data records vs LLVM 23 72-byte records), which corrupts __DATA,__llvm_prf_data and
    # crashes at process exit in `lprofWriteDataImpl`. Passing `-fno-profile-generate` / `-fno-profile-use`
    # in CFLAGS/CXXFLAGS (which cc-rs appends last) keeps C/C++ deps out of Rust's LLVM PGO sections.
    gen_flags="${base_flags:+$base_flags$'\x1f'}--remap-path-prefix=$PGO_WORK=/build/pgo"$'\x1f'"-Cprofile-generate=$PGO_PROFRAW"
    gen_cflags="$base_cflags -ffile-prefix-map=$PGO_WORK=/build/pgo -fno-profile-generate"
    gen_cxxflags="$base_cxxflags -ffile-prefix-map=$PGO_WORK=/build/pgo -fno-profile-generate"
    echo "PGO stage 1/2: building instrumented binaries (LTO=off, debug=0 for fast training build)..."
    STABLE_GIT_COMMIT="$GIT_COMMIT" \
      CFLAGS="$gen_cflags" \
      CXXFLAGS="$gen_cxxflags" \
      CARGO_TARGET_DIR="$PGO_WORK/target-gen" \
      CARGO_ENCODED_RUSTFLAGS="$gen_flags" \
      CARGO_PROFILE_RELEASE_LTO=off \
      CARGO_PROFILE_RELEASE_DEBUG=0 \
      CARGO_PROFILE_RELEASE_CODEGEN_UNITS=4 \
      CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO=off \
      CARGO_NET_GIT_FETCH_WITH_CLI=true \
      cargo build --target aarch64-apple-darwin --release "${BIN_ARGS[@]}"
    for binary in "${BINARIES[@]}"; do
      cp "$PGO_WORK/target-gen/aarch64-apple-darwin/release/$binary" "$PGO_STAGE1/$binary"
    done
    # Drop Stage 1 Cargo intermediates (~9 GiB) before profiling and Stage 2 so peak disk stays low.
    rm -rf "$PGO_WORK/target-gen"
    echo "PGO stage 1/2: running offline Codex training workload..."
    python3 "$PGO_WORKLOAD" --runtime-dir "$PGO_STAGE1" --mode pgo --profraw-dir "$PGO_PROFRAW"
    "$LLVM_PROFDATA" merge -o "$PGO_MERGED" "$PGO_PROFRAW"/*.profraw
    "$LLVM_PROFDATA" show --topn=10 "$PGO_MERGED"
    rm -rf "$PGO_PROFRAW" "$PGO_STAGE1"
  fi
  final_flags="${base_flags:+$base_flags$'\x1f'}--remap-path-prefix=$PGO_WORK=/build/pgo"$'\x1f'"-Cprofile-use=$PGO_MERGED"
  final_cflags="$base_cflags -ffile-prefix-map=$PGO_WORK=/build/pgo -fno-profile-use"
  final_cxxflags="$base_cxxflags -ffile-prefix-map=$PGO_WORK=/build/pgo -fno-profile-use"
fi

if [[ "$SLIM_MODE" == "1" ]]; then
  # Slimmed size-optimized build:
  # - codex-angelo: omits TUI/ratatui/syntect/GenerateTs, uses opt-level=z, fat LTO, single CGU,
  #   panic=abort, -Wl,-dead_strip, and _main-only export list (-18 to -26 MiB vs opt-level=s).
  # - codex-code-mode-host: disables OTEL/WS exporters (--no-default-features), uses opt-level=z,
  #   fat LTO, single CGU (keeps panic=unwind for V8 isolate isolation), -Wl,-dead_strip, and
  #   _main-only export list (strips ~6,324 leaked V8 globals & ~4 MiB __LINKEDIT).
  export CARGO_PROFILE_RELEASE_OPT_LEVEL=z
  export CARGO_PROFILE_RELEASE_LTO=fat
  export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1
  export CARGO_PROFILE_RELEASE_DEBUG=0
  final_cflags="${final_cflags//-O3/-Oz}"
  final_cxxflags="${final_cxxflags//-O3/-Oz}"
elif [[ "$LTO_MODE" == "fat" ]]; then
  export CARGO_PROFILE_RELEASE_LTO=fat
  export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1
else
  export CARGO_PROFILE_RELEASE_LTO=thin
  export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=4
fi

echo "Building final optimized agent runtime (PGO=$USE_PGO LTO=$LTO_MODE SLIM=$SLIM_MODE LLD=${LLD_BIN:-system})..."
export CFLAGS="$final_cflags"
export CXXFLAGS="$final_cxxflags"
export CARGO_ENCODED_RUSTFLAGS="$final_flags"
if [[ "$SLIM_MODE" == "1" ]]; then
  EXPORTS_MAP="$(mktemp "${TMPDIR:-/tmp}/angelo-codex-exports.XXXXXX")"
  printf '_main\n' > "$EXPORTS_MAP"
  trap 'rm -f "$EXPORTS_MAP"; cleanup_pgo' EXIT
  EXTRA_LINK_ARGS=(
    -C link-arg=-Wl,-dead_strip
    -C link-arg=-Wl,-exported_symbols_list
    -C "link-arg=$EXPORTS_MAP"
  )
  if [[ -n "$LLD_BIN" ]]; then
    EXTRA_LINK_ARGS+=(
      -C "link-arg=--ld-path=$LLD_BIN"
      -C link-arg=-Wl,--icf=safe_thunks
      -C link-arg=-Wl,--deduplicate-strings
    )
  fi
  for binary in "${BINARIES[@]}"; do
    if [[ "$binary" == "codex" ]]; then
      STABLE_GIT_COMMIT="$GIT_COMMIT" \
        CARGO_PROFILE_RELEASE_PANIC=abort \
        CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO=off \
        CARGO_NET_GIT_FETCH_WITH_CLI=true \
        cargo rustc --target aarch64-apple-darwin --release -p codex-cli --bin codex-angelo -- \
          "${EXTRA_LINK_ARGS[@]}"
      src_bin="codex-angelo"
    elif [[ "$binary" == "codex-code-mode-host" ]]; then
      STABLE_GIT_COMMIT="$GIT_COMMIT" \
        CARGO_PROFILE_RELEASE_PANIC=unwind \
        CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO=off \
        CARGO_NET_GIT_FETCH_WITH_CLI=true \
        cargo rustc --target aarch64-apple-darwin --release -p codex-code-mode-host --no-default-features --bin codex-code-mode-host -- \
          "${EXTRA_LINK_ARGS[@]}"
      src_bin="codex-code-mode-host"
    else
      STABLE_GIT_COMMIT="$GIT_COMMIT" \
        CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO=off \
        CARGO_NET_GIT_FETCH_WITH_CLI=true \
        cargo build --target aarch64-apple-darwin --release --bin "$binary"
      src_bin="$binary"
    fi
    cp "${CARGO_TARGET_DIR:-target}/aarch64-apple-darwin/release/$src_bin" "$OUT/$binary"
    strip "$OUT/$binary"
    codesign --force --sign - "$OUT/$binary" >/dev/null 2>&1 || true
  done
else
  STABLE_GIT_COMMIT="$GIT_COMMIT" \
    CARGO_PROFILE_RELEASE_SPLIT_DEBUGINFO=packed \
    CARGO_NET_GIT_FETCH_WITH_CLI=true \
    cargo build --target aarch64-apple-darwin --release "${BIN_ARGS[@]}"
  for binary in "${BINARIES[@]}"; do
    cp "${CARGO_TARGET_DIR:-target}/aarch64-apple-darwin/release/$binary" "$OUT/$binary"
    strip -S -x "$OUT/$binary"
  done
fi
python3 "$SOURCE/scripts/angelo/release_checks.py" builder-paths "$OUT" --identity-path "$FORK"
echo "Agent runtime build of $(git rev-parse --short HEAD) (PGO=$USE_PGO LTO=$LTO_MODE): $(cd "$OUT" && pwd)"
