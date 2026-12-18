#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later

# The full-feature macOS arm64 build: Blender's `blender_release.cmake` (Cycles with
# Metal, OpenVDB, USD, Alembic, FFmpeg, audio, i18n, the Quick Look thumbnailer and
# the rest of the release feature set) with Angelo's bundle, icons and splash.
# `build_native.sh` stays the fast editor-validation build.
#
# Never fetches dependencies or Git LFS objects, never signs beyond the ad-hoc
# linker signature (plus the optional ANGELO_DEV_SIGN_ID development identity), and
# never touches an installed Blender. See doc/angelo/native_editor_build.rst.
#
#   ANGELO_AGENT_RUNTIME_DIR  required: the folder with the agent runtime (the patched Codex build:
#                             codex, codex-code-mode-host), installed into Angelo.app/Contents/Helpers
#   ANGELO_RELEASE_BUILD_DIR  output directory (default: ../build-angelo-release)
#   ANGELO_LIBDIR             pre-compiled libraries (default: see below)
#   ANGELO_BUILD_JOBS         parallel jobs (default: 10)
#   ANGELO_RELEASE_CONFIGURE_ONLY=1   configure, then stop before compiling
set -euo pipefail
SOURCE="$(cd "$(dirname "$0")/../.." && pwd)"
# Never beside another run's timed benchmark trial: refused while it holds this machine's lock (load_guard.py).
python3 "$SOURCE/scripts/angelo/load_guard.py" "macOS release build" || exit $?
BUILD="${ANGELO_RELEASE_BUILD_DIR:-$SOURCE/../build-angelo-release}"
JOBS="${ANGELO_BUILD_JOBS:-10}"
if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "arm64" ]]; then
  echo "This preset is for macOS arm64; use Blender's platform build instructions elsewhere." >&2
  exit 1
fi
# Nothing below may smudge LFS content or reach the network.
export GIT_LFS_SKIP_SMUDGE=1

# Pre-compiled libraries: the explicit override, this checkout's own submodule, or
# (for a linked worktree, where the multi-gigabyte submodule is not populated) the
# main checkout's, used read-only.
is_lib_dir() { [[ -e "$1/.git" && -x "$1/python/bin/python3.13" ]]; }
LIBDIR="${ANGELO_LIBDIR:-}"
if [[ -z "$LIBDIR" ]]; then
  if is_lib_dir "$SOURCE/lib/macos_arm64"; then
    LIBDIR="$SOURCE/lib/macos_arm64"
  else
    MAIN="$(git -C "$SOURCE" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p')"
    if [[ -n "$MAIN" ]] && is_lib_dir "$MAIN/lib/macos_arm64"; then
      LIBDIR="$MAIN/lib/macos_arm64"
    fi
  fi
fi
if [[ -z "$LIBDIR" ]] || ! is_lib_dir "$LIBDIR"; then
  echo "Fetch the pinned macOS libraries first, or set ANGELO_LIBDIR; see doc/angelo/native_editor_build.rst." >&2
  exit 1
fi
PINNED="$(git -C "$SOURCE" ls-tree HEAD lib/macos_arm64 2>/dev/null | awk '{print $3}')"
ACTUAL="$(git -C "$LIBDIR" rev-parse HEAD 2>/dev/null || true)"
if [[ -n "$PINNED" && -n "$ACTUAL" && "$PINNED" != "$ACTUAL" ]]; then
  echo "warning: $LIBDIR is at ${ACTUAL:0:12}, this source pins ${PINNED:0:12}" >&2
fi
# A library that is still a Git LFS pointer would fail late, deep inside the link.
for probe in openvdb/lib/libopenvdb.dylib usd/lib/libusd_ms.dylib ffmpeg/lib/libavcodec.a; do
  if [[ ! -s "$LIBDIR/$probe" ]] || [[ "$(head -c 7 "$LIBDIR/$probe")" == "version" ]]; then
    echo "$LIBDIR/$probe is missing or an LFS pointer; the libraries are not fully fetched." >&2
    exit 1
  fi
done
# Source assets (icons, fonts, startup files, splash) are LFS-tracked in the source tree.
for probe in release/datafiles/startup.blend release/datafiles/splash.png release/datafiles/icons_blend/ui.blend; do
  if [[ -e "$SOURCE/$probe" ]] && [[ "$(head -c 7 "$SOURCE/$probe")" == "version" ]]; then
    echo "$SOURCE/$probe is an LFS pointer; run 'git lfs checkout' (local objects only) first." >&2
    exit 1
  fi
done
# Blender's essential brushes and node groups are installed from this separate
# tree. A checkout can have the startup/splash materialized but still contain
# pointers here; that used to produce a successful build with missing features.
if [[ ! -d "$SOURCE/assets" ]]; then
  echo "$SOURCE/assets is missing; restore the tracked essential assets first." >&2
  exit 1
fi
while IFS= read -r -d '' asset; do
  if [[ "$(head -c 7 "$asset")" == "version" ]]; then
    echo "$asset is an LFS pointer; run 'git lfs checkout assets' (local objects only) first." >&2
    exit 1
  fi
done < <(find "$SOURCE/assets" -type f -name '*.blend' -print0)
# The add-on ships Git LFS files too (its images, the Human Base Meshes): a pointer there fails here, not after install.
while IFS= read -r -d '' asset; do
  if [[ "$(head -c 7 "$asset")" == "version" ]] && head -c 43 "$asset" | grep -q '^version https://git-lfs'; then
    echo "$asset is an LFS pointer; run 'git lfs checkout scripts' (local objects only) first." >&2
    exit 1
  fi
done < <(find "$SOURCE/scripts/addons_core/angelo_agent" -type f -size -1024c -print0)
echo "Libraries: $LIBDIR"
# The agent runtime every release bundles (scripts/addons_core/angelo_agent/agent_runtime.json): its files, the
# pinned version and the cache-affinity parameter, asked of the binaries themselves (offline) before compiling.
AGENT_RUNTIME="${ANGELO_AGENT_RUNTIME_DIR:-}"
if [[ -z "$AGENT_RUNTIME" ]]; then
  echo "Set ANGELO_AGENT_RUNTIME_DIR to the folder with the agent runtime (codex, codex-code-mode-host);" \
    "a release bundles it. See doc/angelo/releasing.rst, \"Agent runtime\"." >&2
  exit 1
fi
# The source is exactly its commit: an untracked file would be installed by the folder installs (shipped_sources.py).
python3 "$SOURCE/scripts/angelo/release_checks.py" source-clean "$SOURCE"
# A release ships its own notes dated: What's New draws an undated entry as "Unreleased" (release_dated.py).
python3 "$SOURCE/scripts/angelo/release_checks.py" release-dated "$SOURCE"
python3 "$SOURCE/scripts/angelo/release_checks.py" agent-runtime "$AGENT_RUNTIME" --platform macos
AGENT_RUNTIME="$(cd "$AGENT_RUNTIME" && pwd)"  # CMake records an absolute path.
# Launched with Angelo's flags, the runtime holds a code-mode cell while an Angelo call waits for the person, so the
# model is never handed "Script running" under an approval card (1.0.10 cancelled one 31 s after it appeared). Offline
# and unbilled; a skip means the test never ran on this runtime, so it fails here too.
HOLD_LOG="$(mktemp -t angelo-approval-hold)"
if ! ANGELO_TEST_CODEX="$AGENT_RUNTIME/codex" python3 "$SOURCE/tests/python/angelo_agent/test_native_codex_approval_hold.py" -v \
    >"$HOLD_LOG" 2>&1 || grep -q "skipped" "$HOLD_LOG"; then
  cat "$HOLD_LOG" >&2
  echo "The agent runtime in $AGENT_RUNTIME does not hold a waiting call (test_native_codex_approval_hold.py)." >&2
  exit 1
fi
rm -f "$HOLD_LOG"

# Libraries changed since the last configure (a Blender bump): their old find results go first
# (release_libdir_cache.sh, which says why).
"$SOURCE/scripts/angelo/release_libdir_cache.sh" check "$BUILD" "$LIBDIR" "$ACTUAL"
# The pinned Xcode only (ANGELO_XCODE_PIN; ANGELO_XCODE_OVERRIDE gives the reason for another). It is recorded after
# the configure and must stay the same until the end: every link is checked first (CMake's linker launcher), and the
# whole build after it (release_toolchain_macos.py says why).
TOOLCHAIN="$SOURCE/scripts/angelo/release_toolchain_macos.py"
python3 "$TOOLCHAIN" pin
mkdir -p "$BUILD"
BUILD="$(cd "$BUILD" && pwd)"   # absolute, as CMake records it: the linker launcher runs inside the build folder
python3 "$TOOLCHAIN" check "$BUILD"   # a cache from another Xcode, or with a vanished SDK, goes aside first
LINK_CHECK="python3;$TOOLCHAIN;link;$BUILD;--"

# A release carries no GTest seam (WITH_GTESTS sources), even from a build folder whose cache had the tests on.
cmake -S "$SOURCE" -B "$BUILD" -G Ninja \
  -C "$SOURCE/build_files/cmake/config/blender_release.cmake" \
  -DWITH_GTESTS=OFF \
  -DLIBDIR="$LIBDIR" \
  -DANGELO_AGENT_RUNTIME_DIR="$AGENT_RUNTIME" -DANGELO_REQUIRE_AGENT_RUNTIME=ON \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DCMAKE_C_LINKER_LAUNCHER="$LINK_CHECK" -DCMAKE_CXX_LINKER_LAUNCHER="$LINK_CHECK" \
  -DCMAKE_OBJC_LINKER_LAUNCHER="$LINK_CHECK" -DCMAKE_OBJCXX_LINKER_LAUNCHER="$LINK_CHECK"
# Refused when the configure still names other libraries, or these are not at the source's pin.
"$SOURCE/scripts/angelo/release_libdir_cache.sh" record "$BUILD" "$LIBDIR" "$ACTUAL" "$PINNED"
python3 "$TOOLCHAIN" record "$BUILD"
if [[ "${ANGELO_RELEASE_CONFIGURE_ONLY:-}" == "1" ]]; then
  echo "Configured: $BUILD"
  exit 0
fi
cmake --build "$BUILD" --target install --parallel "$JOBS"
python3 "$TOOLCHAIN" verify "$BUILD" end
# Bundle Angelo's on-device macOS Speech dictation helper in Contents/Helpers (signed alongside other helpers).
if [[ -f "$SOURCE/scripts/angelo/macos/angelo_dictate.swift" ]]; then
  "$SOURCE/scripts/angelo/macos/build_dictate_helper.sh" \
    "$BUILD/bin/Angelo.app/Contents/Helpers/angelo_dictate"
fi
# A file Git LFS never checked out would ship as a text stub: refuse the bundle (release_checks.lfs_pointer_files).
python3 "$SOURCE/scripts/angelo/release_checks.py" lfs-pointers "$BUILD/bin/Angelo.app"
# The app's per-version folder ("5.3"), from the source's BKE_blender_version.h (as source_release.py reads it).
SERIES="$(awk '$1 == "#define" && $2 == "BLENDER_VERSION" { printf "%d.%d", $3 / 100, $3 % 100 }' \
  "$SOURCE/source/blender/blenkernel/BKE_blender_version.h")"
python3 "$SOURCE/scripts/angelo/release_checks.py" tracked-scripts "$BUILD/bin/Angelo.app/Contents/Resources/$SERIES/scripts" \
  --source "$SOURCE" --libdir "$LIBDIR"
# Blender's precompiled Python extensions search only the bundle's lib folder, so one that loads a library beside it
# (MaterialX's renderers) loaded only after another import had loaded that one: give them @loader_path before any
# signature but the linker's (the release signer refuses a bundle without it), then import each alone in a fresh
# process of the app's own Python.
python3 "$SOURCE/scripts/angelo/macos_reach_siblings.py" "$BUILD/bin/Angelo.app"
"$BUILD/bin/Angelo.app/Contents/Resources/$SERIES/python/bin/python3.13" -I "$SOURCE/scripts/angelo/python_import_each.py" \
  "$BUILD/bin/Angelo.app/Contents/Resources"
# No builder path or credential may ship: every file of the bundle, binaries included (release_checks.py
# builder-paths; doc/angelo/releasing.rst, "No builder paths"). The Windows build and publishing run it too.
python3 "$SOURCE/scripts/angelo/release_checks.py" builder-paths "$BUILD/bin/Angelo.app" \
  --identity-path "$SOURCE" --identity-path "$BUILD" --identity-path "$LIBDIR" \
  --report "$BUILD/angelo-builder-paths.json"
# Optional stable development signature (ANGELO_DEV_SIGN_ID); a no-op when unset.
"$SOURCE/scripts/angelo/dev_codesign.sh" "$BUILD/bin/Angelo.app"
echo "Native release app: $BUILD/bin/Angelo.app"
